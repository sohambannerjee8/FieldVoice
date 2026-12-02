"""Invoke the deployed Agent Runtime adapter directly (NOT via Gemini Enterprise) and record evidence.

Proves the adapter -> /internal/enterprise/* -> shared workflow path, and that an unmapped
(forged) end-user identity is refused by the backend. Direct invocation requires
aiplatform.reasoningEngines.query on the project (owner only), which is why platform-supplied
user_id is treated as trusted context.
"""
import datetime as dt
import json
import sys
from pathlib import Path

import vertexai
from vertexai import agent_engines

RESOURCE, USER, MESSAGE, LABEL = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]
vertexai.init(project="fieldvoice-agentforge", location="asia-south1")
ae = agent_engines.get(RESOURCE)
events = list(ae.stream_query(user_id=USER, message=MESSAGE))
calls, responses, text = [], [], []
for ev in events:
    for p in (ev.get("content") or {}).get("parts", []):
        if p.get("function_call"):
            calls.append({"name": p["function_call"]["name"], "args": p["function_call"].get("args")})
        if p.get("function_response"):
            r = p["function_response"].get("response", {})
            responses.append({"name": p["function_response"]["name"], "status": r.get("status"),
                              "detail": str(r.get("detail") or r.get("message") or "")[:200],
                              "workflow": (r.get("workflow") or {}).get("workflow_id"), "pwa_link": r.get("pwa_link")})
        if p.get("text"):
            text.append(p["text"])
out = {"environment": "DIRECT Agent Runtime invocation (not Gemini Enterprise UI)", "resource": RESOURCE,
       "user_id_supplied": USER, "utc": dt.datetime.now(dt.timezone.utc).isoformat(), "message": MESSAGE,
       "tool_calls": calls, "tool_responses": responses, "final_text": " ".join(text)[:800]}
path = Path(__file__).resolve().parents[1] / "evidence" / f"a30-adapter-{LABEL}.json"
path.write_text(json.dumps(out, indent=2, ensure_ascii=False))
print(json.dumps({k: out[k] for k in ("tool_calls", "tool_responses", "final_text")}, indent=1, ensure_ascii=False)[:1800])
