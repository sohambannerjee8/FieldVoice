"""A04 deployed check: durable draft survives a dropped voice session and is rehydrated on reconnect.

1. Create a draft (missing invoice) through the API as the worker.
2. Open a voice WS, authenticate with the first message, then drop it abruptly.
3. Reconnect with the same workflow_id; expect `rehydrated` and an agent turn about the SAME draft.
4. Send the invoice via the text fallback channel; verify the same workflow (same ID, version+1) now VALIDATED.
Also checks a replayed ticket and a ticket in the URL are refused on the live service.
"""
import asyncio
import datetime as dt
import json
import sys
from pathlib import Path

import websockets

sys.path.insert(0, str(Path(__file__).parent))
from cloud_e2e import BASE, Api, login, secret  # noqa: E402

WSS = BASE.replace("https://", "wss://")
EVID = Path(__file__).resolve().parents[1] / "evidence"


async def open_ws(api, wid):
    s, sess = api("POST", "/api/sessions", {"workflow_id": wid})
    ws = await websockets.connect(f"{WSS}/ws/voice/{sess['session_id']}", origin=BASE, max_size=2**22)
    await ws.send(json.dumps({"type": "auth", "ticket": sess["ws_ticket"]}))
    return ws, sess


async def collect(ws, seconds):
    events = []
    try:
        async with asyncio.timeout(seconds):
            while True:
                m = await ws.recv()
                if isinstance(m, str):
                    events.append(json.loads(m))
    except (TimeoutError, websockets.ConnectionClosed):
        pass
    return events


async def main():
    w = Api(BASE, login(BASE, "fv-worker@fieldvoice-agentforge.test", secret("fv-worker-password")))
    out = {"acceptance": ["A04", "A23"], "environment": "DEPLOYED Cloud Run + real gemini-3.8-live", "checks": {}}
    ck = out["checks"]
    s, wf = w("POST", "/api/workflows", {"patch": {"customer_id": "C002", "delivered_qty": 5, "damaged_qty": 0,
                                                    "payment_due_text": "Saturday"}, "source": "voice"})
    wid, v1 = wf["workflow_id"], wf["version"]
    ck["draft_created"] = {"workflow_id": wid, "version": v1, "state": wf["state"]}

    ws, sess = await open_ws(w, wid)
    first = await collect(ws, 6)
    ck["first_session_events"] = [e["type"] for e in first]
    await ws.close()  # abrupt drop, as if network lost

    # replayed ticket on the live service must fail
    replay = await websockets.connect(f"{WSS}/ws/voice/{sess['session_id']}", origin=BASE)
    await replay.send(json.dumps({"type": "auth", "ticket": sess["ws_ticket"]}))
    try:
        await asyncio.wait_for(replay.recv(), 5)
        ck["replay_rejected"] = False
    except websockets.ConnectionClosed as e:
        ck["replay_rejected"] = e.rcvd.code if e.rcvd else True
    # ticket in URL must be refused
    # any query string is refused at the handshake (dummy value: never put a real ticket in a URL)
    try:
        bad = await websockets.connect(f"{WSS}/ws/voice/probe?ticket=not-a-real-ticket", origin=BASE)
        try:
            await asyncio.wait_for(bad.recv(), 5)
            ck["url_query_rejected"] = False
        except websockets.ConnectionClosed as e:
            ck["url_query_rejected"] = f"closed {e.rcvd.code if e.rcvd else ''}"
    except websockets.InvalidStatus as e:
        ck["url_query_rejected"] = f"handshake HTTP {e.response.status_code}"

    ws2, _ = await open_ws(w, wid)
    ev2 = await collect(ws2, 12)
    ck["reconnect_events"] = sorted({e["type"] for e in ev2})
    ck["rehydrated"] = any(e["type"] == "rehydrated" and e.get("workflow_id") == wid for e in ev2)
    ck["agent_after_reconnect"] = " ".join(e.get("text", "") for e in ev2 if e.get("type") == "transcript"
                                           and e.get("role") == "agent")[:400]
    await ws2.send(json.dumps({"type": "text", "text": "Invoice number INV-3310. No reminder needed."}))
    ev3 = await collect(ws2, 25)
    await ws2.close()
    s, wf2 = w("GET", f"/api/workflows/{wid}")
    ck["after_text_turn"] = {"workflow_id": wf2["workflow_id"], "version": wf2["version"], "state": wf2["state"],
                             "invoice_id": wf2["fields"].get("invoice_id"),
                             "blocking": [i["code"] for i in wf2["issues"] if i["blocking"]]}
    ck["same_workflow_no_duplicate"] = wf2["workflow_id"] == wid and wf2["version"] > v1
    ck["draft_events"] = [e.get("result", {}).get("status") for e in ev3 if e.get("type") == "draft"]
    out["utc"] = dt.datetime.now(dt.timezone.utc).isoformat()
    p = EVID / f"a04-reconnect-{dt.datetime.now(dt.timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.json"
    p.write_text(json.dumps(out, indent=2, ensure_ascii=False))
    print(json.dumps(ck, indent=1, ensure_ascii=False))
    print("evidence:", p)


asyncio.run(main())
