"""FastAPI app: health/readiness, REST, Enterprise internal API, demo claims, WS voice, static PWA."""
from __future__ import annotations

import os
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.websockets import WebSocket

from .auth import AuthError
from .config import Settings
from .deps import Container

MAX_BODY_BYTES = 32 * 1024
WS_AUTH_TIMEOUT_S = 5
MAX_UNAUTH_WS = 20
STATIC_DIR = Path(os.environ.get("FRONTEND_DIST", Path(__file__).resolve().parents[1] / "static"))


def create_app(settings: Settings | None = None, container: Container | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    problems = settings.problems()
    c = container or (Container(settings) if not problems else None)

    if not settings.is_mock:
        # ADK/genai read the Live location from env; set it explicitly so it is never silently defaulted.
        os.environ["GOOGLE_GENAI_USE_VERTEXAI"] = "TRUE"
        os.environ["GOOGLE_CLOUD_LOCATION"] = settings.live_location
        if settings.project:
            os.environ["GOOGLE_CLOUD_PROJECT"] = settings.project
    docs = settings.is_mock  # no public API docs / OpenAPI schema in cloud mode
    app = FastAPI(title="FieldVoice", version="0.1.0", docs_url="/docs" if docs else None,
                  redoc_url=None, openapi_url="/openapi.json" if docs else None)
    if settings.allowed_origins:
        app.add_middleware(CORSMiddleware, allow_origins=settings.allowed_origins, allow_credentials=False,
                           allow_methods=["GET", "POST", "PATCH"], allow_headers=["authorization", "content-type"])

    @app.middleware("http")
    async def limits_and_headers(request: Request, call_next):
        cl = request.headers.get("content-length")
        if cl and cl.isdigit() and int(cl) > MAX_BODY_BYTES:
            return JSONResponse(status_code=413, content={"detail": "request body too large"})
        resp = await call_next(request)
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("Referrer-Policy", "no-referrer")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("Permissions-Policy", "microphone=(self), camera=(), geolocation=()")
        if request.url.path.startswith(("/api/", "/internal/", "/demo-claims/")):
            resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.exception_handler(AuthError)
    async def _auth_err(request: Request, exc: AuthError):
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})

    # Note: Cloud Run's frontend reserves /healthz, so the public liveness path is /livez.
    @app.get("/livez")
    @app.get("/healthz")
    def healthz():
        return {"status": "ok", "mode": settings.app_mode, "live_model": settings.live_model,
                "live_location": settings.live_location}

    @app.get("/readyz")
    def readyz():
        if problems:
            # problem text names missing keys only, never values
            raise HTTPException(status_code=503, detail={"ready": False, "problems": problems})
        return {"ready": True, "mode": settings.app_mode, "mock": settings.is_mock}

    @app.get("/api/public-config")
    def public_config():
        # Non-secret values the PWA needs. The web API key is a restricted browser key, not a secret.
        return {"mode": settings.app_mode, "mock": settings.is_mock, "firebase_project": settings.firebase_project,
                "firebase_web_api_key": settings.firebase_web_api_key, "hold_duration_ms": settings.hold_duration_ms,
                "max_session_seconds": settings.max_voice_session_s, "voice_enabled": settings.voice_enabled}

    if c is not None:
        from .api.enterprise import build_enterprise_router
        from .api.routes import build_router
        from .api.tasks import build_tasks_router
        from .api.demo_claims import build_demo_claims_router
        app.include_router(build_router(c))
        app.include_router(build_enterprise_router(c))
        app.include_router(build_tasks_router(c))
        app.include_router(build_demo_claims_router(c))

        pending = {"n": 0}

        @app.websocket("/ws/voice/{session_id}")
        async def ws_voice(ws: WebSocket, session_id: str):
            import asyncio
            import json as _json
            origin = ws.headers.get("origin")
            if (settings.allowed_origins and origin not in settings.allowed_origins) or len(session_id) > 40:
                await ws.close(code=4403)
                return
            if ws.query_params:  # credentials are never accepted in the URL
                await ws.close(code=4400)
                return
            if pending["n"] >= MAX_UNAUTH_WS:
                await ws.close(code=4429)
                return
            pending["n"] += 1
            actor = workflow_id = None
            try:
                await ws.accept()
                try:
                    raw = await asyncio.wait_for(ws.receive(), timeout=WS_AUTH_TIMEOUT_S)
                except asyncio.TimeoutError:
                    await ws.close(code=4408)
                    return
                text = raw.get("text") if raw.get("type") == "websocket.receive" else None
                if not text or len(text) > 512:
                    await ws.close(code=4401)
                    return
                try:
                    msg = _json.loads(text)
                    if msg.get("type") != "auth":
                        raise ValueError
                    actor, workflow_id = c.auth.redeem_ticket(msg.get("ticket"), session_id)
                except (ValueError, AuthError, AttributeError, TypeError):
                    await ws.close(code=4401)
                    return
            finally:
                pending["n"] -= 1
            await ws.send_text(_json.dumps({"type": "authenticated"}))
            from .voice import VoiceSession
            await VoiceSession(c, actor, ws, workflow_id).run()

    if STATIC_DIR.is_dir():
        app.mount("/assets", StaticFiles(directory=STATIC_DIR / "assets"), name="assets")

        @app.get("/{full_path:path}")
        def spa(full_path: str):
            if full_path.startswith(("api/", "internal/", "ws/", "demo-claims/")):
                raise HTTPException(status_code=404)
            index = STATIC_DIR / "index.html"
            if index.is_file():
                return FileResponse(index)
            raise HTTPException(status_code=404)

    app.state.container = c
    app.state.settings = settings
    return app


app = create_app()
