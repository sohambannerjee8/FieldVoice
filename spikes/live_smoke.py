"""A01 spike: real Gemini Live native-audio round trip through Google ADK on Vertex AI.

Streams synthetic 16 kHz PCM16LE speech fixtures to the configured Live model via
ADK ``Runner.run_live`` and records transcripts, a harmless tool call, output audio
byte counts and latencies to ``evidence/a01-live-smoke-<ts>.json``.

Never switches model or region silently. Never writes raw audio or credentials.
Usage:
  GOOGLE_CLOUD_PROJECT=fieldvoice-agentforge LIVE_MODEL=gemini-3.8-live \
  LIVE_LOCATION=asia-south1 python live_smoke.py --live [--probe-custom-vocabulary]
"""
from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import json
import os
import sys
import time
import wave
from pathlib import Path

FALLBACK_MODEL = "gemini-live-2.5-flash-native-audio"
FALLBACK_LOCATION = "us-central1"
FALLBACK_RETIREMENT = "2026-12-13"
ROOT = Path(__file__).resolve().parent
EVIDENCE_DIR = ROOT.parent / "evidence"
FIXTURES = ["en_time", "hi_delivery", "hinglish_hero"]

SYSTEM_INSTRUCTION = (
    "You are a spike test assistant for a delivery app. Reply briefly in the user's language. "
    "When the user asks for the time, call get_server_time. "
    "If a tool returns an error, tell the user instead of retrying. "
    "Never issue more than two consecutive tool calls without speaking to the user."
)


class ConfigError(SystemExit):
    pass


def get_server_time() -> dict:
    """Returns the current server time in Asia/Kolkata. Harmless, read-only."""
    now = dt.datetime.now(dt.timezone(dt.timedelta(hours=5, minutes=30)))
    return {"status": "ok", "retryable": False, "message": f"Server time is {now.isoformat(timespec='seconds')}",
            "server_time": now.isoformat(timespec="seconds")}


def resolve_config(args: argparse.Namespace, env: dict) -> dict:
    project = env.get("GOOGLE_CLOUD_PROJECT")
    model = env.get("LIVE_MODEL")
    location = env.get("LIVE_LOCATION")
    if not project or not model or not location:
        raise ConfigError("CONFIG ERROR: GOOGLE_CLOUD_PROJECT, LIVE_MODEL and LIVE_LOCATION are required")
    fallback = False
    if args.fallback:
        if not args.fallback_approval_ref:
            raise ConfigError("CONFIG ERROR: --fallback requires --fallback-approval-ref")
        model, location, fallback = FALLBACK_MODEL, FALLBACK_LOCATION, True
    elif model == FALLBACK_MODEL:
        raise ConfigError("CONFIG ERROR: fallback model selected without --fallback approval")
    return {"project": project, "model": model, "location": location, "fallback": fallback}


def read_pcm(path: Path) -> bytes:
    with wave.open(str(path), "rb") as w:
        if w.getframerate() != 16000 or w.getsampwidth() != 2 or w.getnchannels() != 1:
            raise ValueError(f"{path.name}: need 16 kHz mono PCM16")
        return w.readframes(w.getnframes())


async def run_clip(cfg: dict, clip: str, vocab: list[str] | None) -> dict:
    from google.adk.agents import Agent
    from google.adk.agents.live_request_queue import LiveRequestQueue
    from google.adk.agents.run_config import RunConfig, StreamingMode
    from google.adk.runners import InMemoryRunner
    from google.genai import types

    agent = Agent(name="spike_agent", model=cfg["model"], instruction=SYSTEM_INSTRUCTION, tools=[get_server_time])
    runner = InMemoryRunner(agent=agent, app_name="fieldvoice_spike")
    session = await runner.session_service.create_session(app_name="fieldvoice_spike", user_id="spike-user")
    in_tx = types.AudioTranscriptionConfig(custom_vocabulary=vocab) if vocab else types.AudioTranscriptionConfig()
    run_config = RunConfig(
        streaming_mode=StreamingMode.BIDI,
        response_modalities=["AUDIO"],
        input_audio_transcription=in_tx,
        output_audio_transcription=types.AudioTranscriptionConfig(),
    )
    queue = LiveRequestQueue()
    pcm = read_pcm(ROOT / "fixtures" / f"{clip}.wav")
    result = {"clip": clip, "input_transcript": "", "output_transcript": "", "tool_calls": [], "tool_results": [],
              "audio_out_bytes": 0, "errors": []}
    t0 = time.monotonic()
    first_audio = None
    first_final_in = None

    async def sender():
        chunk = 3200  # 100 ms at 16 kHz * 2 bytes
        for i in range(0, len(pcm), chunk):
            queue.send_realtime(types.Blob(data=pcm[i:i + chunk], mime_type="audio/pcm;rate=16000"))
            await asyncio.sleep(0.1)
        silence = b"\x00" * chunk
        for _ in range(20):  # 2 s trailing silence for server VAD end-of-speech
            queue.send_realtime(types.Blob(data=silence, mime_type="audio/pcm;rate=16000"))
            await asyncio.sleep(0.1)

    send_task = asyncio.create_task(sender())
    speech_end = len(pcm) / 32000.0
    try:
        async def consume():
            nonlocal first_audio, first_final_in
            async for ev in runner.run_live(user_id="spike-user", session_id=session.id,
                                            live_request_queue=queue, run_config=run_config):
                if getattr(ev, "input_transcription", None) and ev.input_transcription.text:
                    result["input_transcript"] += ev.input_transcription.text
                    if getattr(ev.input_transcription, "finished", False) and first_final_in is None:
                        first_final_in = time.monotonic() - t0
                if getattr(ev, "output_transcription", None) and ev.output_transcription.text:
                    result["output_transcript"] += ev.output_transcription.text
                for fc in ev.get_function_calls() or []:
                    result["tool_calls"].append({"name": fc.name, "args": dict(fc.args or {})})
                for fr in ev.get_function_responses() or []:
                    result["tool_results"].append({"name": fr.name, "response": fr.response})
                if ev.content and ev.content.parts:
                    for p in ev.content.parts:
                        if p.inline_data and p.inline_data.data and (p.inline_data.mime_type or "").startswith("audio"):
                            result["audio_out_bytes"] += len(p.inline_data.data)
                            if first_audio is None:
                                first_audio = time.monotonic() - t0
                if getattr(ev, "turn_complete", False) and result["audio_out_bytes"] > 0:
                    return
        await asyncio.wait_for(consume(), timeout=45)
    except asyncio.TimeoutError:
        result["errors"].append("timeout waiting for turn_complete (45 s)")
    except Exception as e:  # record exact error for evidence
        result["errors"].append(f"{type(e).__name__}: {str(e)[:500]}")
    finally:
        send_task.cancel()
        queue.close()
    result["speech_seconds"] = round(speech_end, 2)
    result["first_audio_s_from_stream_start"] = round(first_audio, 2) if first_audio else None
    result["first_audio_s_after_speech_end"] = round(first_audio - speech_end, 2) if first_audio else None
    result["final_input_transcript_s"] = round(first_final_in, 2) if first_final_in else None
    result["audio_out_seconds"] = round(result["audio_out_bytes"] / 48000.0, 2)
    return result


async def main_async(cfg: dict, vocab: list[str] | None, clips: list[str]) -> dict:
    import google.adk
    import google.genai
    out = {"acceptance_id": "A01", "environment": "local -> real Vertex AI Live API", "label":
           ("FALLBACK (retires " + FALLBACK_RETIREMENT + ")") if cfg["fallback"] else "primary",
           "model": cfg["model"], "location": cfg["location"], "project": cfg["project"],
           "google_adk": google.adk.__version__, "google_genai": google.genai.__version__,
           "python": sys.version.split()[0], "custom_vocabulary": vocab or None,
           "started_utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "clips": []}
    for clip in clips:
        out["clips"].append(await run_clip(cfg, clip, vocab))
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--live", action="store_true", help="contact the real cloud model (billable)")
    ap.add_argument("--fallback", action="store_true")
    ap.add_argument("--fallback-approval-ref")
    ap.add_argument("--probe-custom-vocabulary", action="store_true")
    ap.add_argument("--clips", default=",".join(FIXTURES))
    args = ap.parse_args(argv)
    cfg = resolve_config(args, dict(os.environ))
    if not args.live:
        print("Dry run: pass --live to contact the cloud model. Config:", json.dumps(cfg))
        return 0
    os.environ["GOOGLE_GENAI_USE_VERTEXAI"] = "TRUE"
    os.environ["GOOGLE_CLOUD_LOCATION"] = cfg["location"]
    vocab = ["Sharma Traders", "Mehta Stores", "INV-2291", "FieldVoice"] if args.probe_custom_vocabulary else None
    out = asyncio.run(main_async(cfg, vocab, args.clips.split(",")))
    EVIDENCE_DIR.mkdir(exist_ok=True)
    ts = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = EVIDENCE_DIR / f"a01-live-smoke-{ts}.json"
    path.write_text(json.dumps(out, indent=2, ensure_ascii=False, default=str))
    print(json.dumps(out, indent=2, ensure_ascii=False, default=str))
    print("evidence:", path)
    ok = all(c["audio_out_bytes"] > 0 and c["input_transcript"] and not c["errors"] for c in out["clips"])
    return 0 if ok else 2


if __name__ == "__main__":
    sys.exit(main())
