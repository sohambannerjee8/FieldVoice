"""Authentication: Firebase ID tokens (browser), one-use WS tickets, Google OIDC (internal callers).

Identity and role are derived only from verified tokens + the server UID allowlist.
Nothing from request bodies, model tool arguments or headers of non-adapter callers is trusted.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import secrets
import threading
import time
from typing import Callable

from fastapi import HTTPException, Request

from .config import Settings
from .schemas import Actor, Role
from .store import AlreadyExists, Store

TICKETS = "ws_tickets"
TICKET_TTL_S = 30
TICKET_SCHEMA = 2  # v1 tickets (sent in the URL query) are no longer accepted
MOCK_TOKENS = {"mock-worker-token": ("mock-worker-uid", Role.WORKER), "mock-manager-token": ("mock-manager-uid", Role.MANAGER)}


class AuthError(HTTPException):
    def __init__(self, status: int, detail: str):
        super().__init__(status_code=status, detail=detail)


def bearer(request: Request) -> str:
    h = request.headers.get("authorization", "")
    if not h.lower().startswith("bearer ") or len(h) > 4096:
        raise AuthError(401, "missing bearer token")
    return h[7:].strip()


class FirebaseVerifier:
    def __init__(self, project: str):
        import firebase_admin
        from firebase_admin import auth
        self._auth = auth
        try:
            self.app = firebase_admin.get_app("fieldvoice")
        except ValueError:
            self.app = firebase_admin.initialize_app(options={"projectId": project}, name="fieldvoice")

    def __call__(self, token: str) -> dict:
        try:
            claims = self._auth.verify_id_token(token, app=self.app, check_revoked=False, clock_skew_seconds=5)
        except Exception as e:
            raise AuthError(401, f"invalid Firebase ID token ({type(e).__name__})") from e
        if claims.get("firebase", {}).get("sign_in_provider") not in ("password",):
            raise AuthError(401, "unsupported sign-in provider")
        return claims


class OidcVerifier:
    """Verifies Google-signed OIDC ID tokens for internal callers (Cloud Tasks, Enterprise adapter)."""

    def __init__(self, audience: str):
        from google.auth.transport import requests as greq
        from google.oauth2 import id_token
        self.audience, self._id_token, self._req = audience, id_token, greq.Request()

    def __call__(self, token: str) -> dict:
        if not self.audience:
            raise AuthError(503, "internal audience not configured")
        try:
            claims = self._id_token.verify_oauth2_token(token, self._req, audience=self.audience)
        except Exception as e:
            raise AuthError(401, f"invalid OIDC token ({type(e).__name__})") from e
        if claims.get("iss") not in ("https://accounts.google.com", "accounts.google.com"):
            raise AuthError(401, "bad issuer")
        if not claims.get("email_verified"):
            raise AuthError(401, "unverified caller email")
        return claims


class RateLimiter:
    def __init__(self, per_minute: int = 120):
        self.per_minute, self._hits, self._lock = per_minute, {}, threading.Lock()

    def check(self, key: str) -> None:
        now = time.monotonic()
        with self._lock:
            q = [t for t in self._hits.get(key, []) if now - t < 60]
            if len(q) >= self.per_minute:
                raise AuthError(429, "rate limit")
            q.append(now)
            self._hits[key] = q


class Authenticator:
    def __init__(self, settings: Settings, store: Store, firebase: Callable[[str], dict] | None,
                 oidc: Callable[[str], dict] | None, clock):
        self.s, self.store, self.firebase, self.oidc, self.clock = settings, store, firebase, oidc, clock
        self.rate = RateLimiter()

    def role_for(self, uid: str) -> Role:
        if uid in self.s.worker_uids:
            return Role.WORKER
        if uid in self.s.manager_uids:
            return Role.MANAGER
        raise AuthError(403, "account is not on the FieldVoice allowlist")

    def user(self, request: Request) -> Actor:
        token = bearer(request)
        if self.s.is_mock and token in MOCK_TOKENS:
            uid, role = MOCK_TOKENS[token]
            actor = Actor(uid=uid, role=role, email=f"{role.value}@mock.local", via="firebase")
        else:
            if self.firebase is None:
                raise AuthError(401 if self.s.is_mock else 503,
                                "invalid token" if self.s.is_mock else "Firebase auth not configured")
            claims = self.firebase(token)
            uid = claims["uid"] if "uid" in claims else claims["sub"]
            actor = Actor(uid=uid, role=self.role_for(uid), email=claims.get("email"), via="firebase")
        self.rate.check(actor.uid)
        return actor

    def internal(self, request: Request, allowed: list[str]) -> dict:
        if self.oidc is None:
            raise AuthError(503, "internal auth not configured")
        claims = self.oidc(bearer(request))
        if (claims.get("email") or "").lower() not in allowed:
            raise AuthError(403, "caller service identity not allowed")
        return claims

    def enterprise_actor(self, request: Request) -> Actor:
        """Adapter SA OIDC + trusted end-user identity forwarded by adapter code from platform context."""
        self.internal(request, self.s.enterprise_adapter_sas)
        user_email = (request.headers.get("x-fv-enterprise-user") or "").strip().lower()
        if not user_email:
            raise AuthError(403, "no trusted Enterprise end-user identity in invocation context")
        uid = self.s.enterprise_user_map.get(user_email)
        if not uid or uid not in self.s.worker_uids:
            raise AuthError(403, "Enterprise user is not mapped to a FieldVoice worker")
        self.rate.check("ent:" + uid)
        return Actor(uid=uid, role=Role.ENTERPRISE_ADAPTER, email=user_email, via="enterprise")

    # ---- one-use WebSocket tickets (sent in the first WS message, never in the URL) ----
    def mint_ticket(self, actor: Actor, workflow_id: str | None) -> tuple[str, str, dt.datetime]:
        """Returns (session_id, ticket, expires_at). The ticket is bound to actor + session_id."""
        if actor.role != Role.WORKER:
            raise AuthError(403, "voice sessions are for workers")
        if workflow_id is not None and (not isinstance(workflow_id, str) or len(workflow_id) > 64):
            raise AuthError(400, "bad workflow id")
        session_id, ticket = secrets.token_urlsafe(12), secrets.token_urlsafe(32)
        exp = self.clock.now() + dt.timedelta(seconds=TICKET_TTL_S)
        doc = {"uid": actor.uid, "role": actor.role.value, "email": actor.email, "workflow_id": workflow_id,
               "session_id": session_id, "schema": TICKET_SCHEMA, "expires_at": exp.isoformat(), "used": False}
        self.store.run_transaction(lambda t: t.create(TICKETS, _th(ticket), doc))
        return session_id, ticket, exp

    def redeem_ticket(self, ticket: str, session_id: str) -> tuple[Actor, str | None]:
        """Atomically consume a ticket. Fails closed on replay, expiry, wrong session or legacy schema."""
        if not isinstance(ticket, str) or not ticket or len(ticket) > 100 or not session_id:
            raise AuthError(401, "bad ticket")
        now = self.clock.now()

        def fn(t):
            d = t.get(TICKETS, _th(ticket))
            if not d or d.get("used") or d.get("schema") != TICKET_SCHEMA:
                return None
            if dt.datetime.fromisoformat(d["expires_at"]) <= now:
                return None
            d["used"] = True  # consume even if the session binding is wrong: a leaked ticket dies on first try
            t.set(TICKETS, _th(ticket), d)
            return d if secrets.compare_digest(d.get("session_id", ""), session_id) else None
        try:
            d = self.store.run_transaction(fn)
        except AlreadyExists:
            d = None
        if not d:
            raise AuthError(401, "ticket invalid, used or expired")
        role = self.role_for(d["uid"]) if not (self.s.is_mock and d["uid"].startswith("mock-")) else Role(d["role"])
        return Actor(uid=d["uid"], role=role, email=d.get("email"), via="firebase"), d.get("workflow_id")


def _th(ticket: str) -> str:
    return hashlib.sha256(ticket.encode()).hexdigest()
