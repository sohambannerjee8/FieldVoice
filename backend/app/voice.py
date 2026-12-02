"""WebSocket voice bridge: PWA <-> ADK run_live <-> gemini-3.8-live.

Server owns truth. The model's read_back tool arms nothing; arming happens only when the
server re-evaluates the FINAL input transcription of a fresh user turn against the grammar,
and only after read_back has been presented. Confirmation never happens over the socket.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json

from starlette.websockets import WebSocket, WebSocketDisconnect, WebSocketState

from .agent import SYSTEM_INSTRUCTION, build_tools
from .schemas import Actor, WorkflowState
from .seed_data import VOCABULARY

INPUT_RATE, OUTPUT_RATE = 16000, 24000
MAX_FRAME_BYTES = 64 * 1024
MAX_SESSION_AUDIO_BYTES = 12 * 1024 * 1024  # ~6 min of 16 kHz PCM16


async def _send(ws: WebSocket, **msg) -> None:
    if ws.client_state == WebSocketState.CONNECTED:
        await ws.send_text(json.dumps(msg, default=str))


class VoiceSession:
    def __init__(self, container, actor: Actor, ws: WebSocket, workflow_id: str | None):
        self.c, self.actor, self.ws = container, actor, ws
        self.state = {"workflow_id": workflow_id}
        self.turn_started_at: dt.datetime | None = None
        self.user_final = ""
        self.recent_agent_text = ""
        self.pending_readback: str | None = None  # challenge id awaiting end of the agent's spoken turn
        self.audio_in_bytes = 0

    async def run(self) -> None:
        s = self.c.settings
        if not s.voice_enabled:
            await _send(self.ws, type="error", code="voice_disabled",
                        message="Voice is disabled; use text fallback and the Confirm button.")
            return
        try:
            from google.adk.agents import Agent
            from google.adk.agents.live_request_queue import LiveRequestQueue
            from google.adk.agents.run_config import RunConfig, StreamingMode
            from google.adk.runners import InMemoryRunner
            from google.genai import types
        except Exception as e:  # pragma: no cover - import guarded
            await _send(self.ws, type="error", code="voice_unavailable", message=f"voice stack error: {e}")
            return

        tools = build_tools(self.c.svc, self.actor, self.state)
        agent = Agent(name="fieldvoice", model=s.live_model, instruction=SYSTEM_INSTRUCTION, tools=tools)
        runner = InMemoryRunner(agent=agent, app_name="fieldvoice")
        session = await runner.session_service.create_session(app_name="fieldvoice", user_id=self.actor.uid)
        queue = LiveRequestQueue()
        run_config = RunConfig(
            streaming_mode=StreamingMode.BIDI, response_modalities=["AUDIO"],
            input_audio_transcription=types.AudioTranscriptionConfig(custom_vocabulary=VOCABULARY),
            output_audio_transcription=types.AudioTranscriptionConfig(),
            session_resumption=types.SessionResumptionConfig(),
            max_llm_calls=400,
        )
        await _send(self.ws, type="ready", workflow_id=self.state["workflow_id"],
                    hold_duration_ms=s.hold_duration_ms, max_session_seconds=s.max_voice_session_s)
        if self.state["workflow_id"]:
            note = self.rehydration_note()
            if note:  # durable server draft is the source of truth after a reconnect
                queue.send_content(types.Content(role="user", parts=[types.Part.from_text(text=note)]))
                await _send(self.ws, type="rehydrated", workflow_id=self.state["workflow_id"])

        async def pump_client():
            while True:
                raw = await self.ws.receive()
                if raw.get("type") == "websocket.disconnect":
                    raise WebSocketDisconnect()
                if raw.get("bytes") is not None:
                    data = raw["bytes"]
                    self.audio_in_bytes += len(data)
                    if len(data) > MAX_FRAME_BYTES or self.audio_in_bytes > MAX_SESSION_AUDIO_BYTES:
                        await _send(self.ws, type="error", code="audio_limit", message="Audio limit reached.")
                        raise WebSocketDisconnect()
                    queue.send_realtime(types.Blob(data=data, mime_type=f"audio/pcm;rate={INPUT_RATE}"))
                elif raw.get("text"):
                    if len(raw["text"]) > 4096:
                        raise WebSocketDisconnect()
                    await self._handle_control(json.loads(raw["text"]), queue, types)

        async def pump_model():
            async for ev in runner.run_live(user_id=self.actor.uid, session_id=session.id,
                                            live_request_queue=queue, run_config=run_config):
                await self._on_event(ev)

        tasks = [asyncio.create_task(pump_client()), asyncio.create_task(pump_model())]
        try:
            await asyncio.wait_for(asyncio.gather(*tasks), timeout=s.max_voice_session_s)
        except (WebSocketDisconnect, asyncio.TimeoutError):
            pass
        except Exception as e:  # pragma: no cover
            await _send(self.ws, type="error", code="session_error", message=str(e)[:200])
        finally:
            for t in tasks:
                t.cancel()
            queue.close()

    def rehydration_note(self) -> str | None:
        """Summary of the persisted draft for a resumed session (no secrets, no approval authority)."""
        from .schemas import EDITABLE_STATES
        wf = self.c.svc.get(self.actor, self.state["workflow_id"])
        if wf.owner_uid != self.actor.uid or wf.state not in EDITABLE_STATES:
            self.state["workflow_id"] = None if wf.owner_uid != self.actor.uid else wf.workflow_id
            return None
        f = wf.fields
        open_q = [i.message for i in wf.issues if i.blocking]
        return (f"[Session resumed by server] Continue the existing draft {wf.workflow_id} (version {wf.version}, "
                f"state {wf.state.value}). Known: customer={wf.customer_display or f.customer_id}, invoice={f.invoice_id}, "
                f"delivered={f.delivered_qty}, damaged={f.damaged_qty}, due={f.payment_due_date or f.payment_due_text}. "
                f"Outstanding: {'; '.join(open_q) if open_q else 'none, call read_back'}. Do not re-ask known fields. "
                "Briefly tell the worker the session reconnected.")

    async def _handle_control(self, msg: dict, queue, types) -> None:
        kind = msg.get("type")
        if kind == "text":  # text fallback input
            if self.turn_started_at is None:
                self.turn_started_at = self.c.clock.now()
            queue.send_content(types.Content(role="user", parts=[types.Part.from_text(text=msg.get("text", "")[:2000])]))
        elif kind == "end_turn":
            queue.send_realtime(types.Blob(data=b"\x00" * 3200, mime_type=f"audio/pcm;rate={INPUT_RATE}"))
        elif kind == "stop":
            raise WebSocketDisconnect()

    async def _on_event(self, ev) -> None:
        sc = getattr(ev, "input_transcription", None)
        if sc and sc.text:
            if self.turn_started_at is None:  # fresh user turn begins with its first transcribed speech
                self.turn_started_at = self.c.clock.now()
            finished = bool(getattr(sc, "finished", False))
            if finished:
                final_text = sc.text.strip() or self.user_final.strip()
                self.user_final = ""
                await _send(self.ws, type="transcript", role="user", text=final_text, final=True)
                await self._evaluate_arm(final_text)
            else:
                self.user_final += sc.text
                await _send(self.ws, type="transcript", role="user", text=sc.text, final=False)
        if getattr(ev, "turn_complete", False) and self.pending_readback:
            wid = self.state.get("workflow_id")
            if wid:  # the agent finished speaking the read-back: arming window may open
                self.c.svc.mark_readback_spoken(self.actor, wid, self.pending_readback)
                await _send(self.ws, type="readback_spoken", workflow_id=wid)
            self.pending_readback = None
        if getattr(ev, "interrupted", False):
            await _send(self.ws, type="interrupted")
        oc = getattr(ev, "output_transcription", None)
        if oc and oc.text:
            self.recent_agent_text = (self.recent_agent_text + " " + oc.text)[-400:]
            await _send(self.ws, type="transcript", role="agent", text=oc.text,
                        final=getattr(oc, "finished", False))
        if ev.content and ev.content.parts:
            for p in ev.content.parts:
                if p.inline_data and p.inline_data.data and (p.inline_data.mime_type or "").startswith("audio"):
                    await self._send_audio(p.inline_data.data)
        for fr in ev.get_function_responses() or []:
            resp = fr.response if isinstance(fr.response, dict) else {}
            if fr.name == "read_back" and resp.get("status") == "ok":
                wid = self.state.get("workflow_id")
                if wid:
                    wf = self.c.svc.get(self.actor, wid)
                    if wf.challenge:
                        self.pending_readback = wf.challenge.challenge_id  # marked at turn_complete
                    await _send(self.ws, type="approval_required", workflow_id=wid,
                                readback=resp.get("readback"), actions=resp.get("actions", []),
                                challenge_id=wf.challenge.challenge_id if wf.challenge else None,
                                version=wf.version, canonical_hash=wf.canonical_hash)
            elif fr.name in ("propose_draft", "request_clarification"):
                await _send(self.ws, type="draft", workflow_id=self.state.get("workflow_id"), result=resp)

    async def _send_audio(self, data: bytes) -> None:
        if self.ws.client_state == WebSocketState.CONNECTED:
            await self.ws.send_bytes(data)

    async def _evaluate_arm(self, final_text: str) -> None:
        wid = self.state.get("workflow_id")
        if not wid:
            return
        wf = self.c.svc.get(self.actor, wid)
        if wf.state not in (WorkflowState.AWAITING_CONFIRMATION, WorkflowState.ARMED):
            self.turn_started_at = None
            return
        armed, reason = self.c.svc.arm(self.actor, wid, final_text, self.turn_started_at or self.c.clock.now(),
                                       recent_agent_text=self.recent_agent_text, is_final=True)
        await _send(self.ws, type="arm_state", workflow_id=wid, armed=armed, reason=reason,
                    message=("Armed. Press and hold Confirm to authorize." if armed else
                             "Not armed; press and hold Confirm, or say yes clearly after the read-back."))
        self.turn_started_at = None
