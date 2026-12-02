"""Deploy the FieldVoice Enterprise adapter to Agent Engine (Agent Runtime).

Billable; run with --apply and an owner approval ref. Records evidence (resource name or the
exact error) to evidence/. Never prints 'registered' unless Enterprise registration also succeeds.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
from pathlib import Path

EVID = Path(__file__).resolve().parents[1] / "evidence"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="actually deploy (billable)")
    ap.add_argument("--approval-ref", default=os.environ.get("OWNER_APPROVAL_REF", ""))
    ap.add_argument("--project", default=os.environ.get("GOOGLE_CLOUD_PROJECT", "fieldvoice-agentforge"))
    ap.add_argument("--location", default=os.environ.get("ADAPTER_RUNTIME_LOCATION", "asia-south1"))
    ap.add_argument("--staging-bucket", default=os.environ.get("ADAPTER_STAGING_BUCKET", ""))
    ap.add_argument("--backend-base", default=os.environ.get("FV_BACKEND_BASE", ""))
    args = ap.parse_args(argv)

    plan = {"action": "deploy Agent Engine adapter", "project": args.project, "location": args.location,
            "model": os.environ.get("ADAPTER_MODEL", "gemini-3.8-flash"),
            "backend_base": args.backend_base or "(unset; set FV_BACKEND_BASE before real invocation)"}
    if not args.apply:
        print("DRY RUN. Would deploy:\n" + json.dumps(plan, indent=2))
        print("Re-run with --apply --approval-ref <decision-log ref>. Requires a staging bucket.")
        return 0
    if not args.approval_ref:
        print("REFUSED: --apply requires --approval-ref (recorded owner approval).", file=sys.stderr)
        return 2
    if args.location == "us-central1" and not os.environ.get("CROSS_REGION_REASON"):
        print("REFUSED: us-central1 adapter requires CROSS_REGION_REASON.", file=sys.stderr)
        return 2

    import cloudpickle
    import vertexai
    from vertexai import agent_engines
    from vertexai.preview import reasoning_engines

    import agent as agent_module
    from agent import root_agent
    # Serialize the agent module by value so the runtime container needs no 'import agent'.
    cloudpickle.register_pickle_by_value(agent_module)

    staging = args.staging_bucket or f"gs://{args.project}-agentstaging-{args.location}"
    vertexai.init(project=args.project, location=args.location, staging_bucket=staging)
    app = reasoning_engines.AdkApp(agent=root_agent, enable_tracing=False)

    ts = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    EVID.mkdir(exist_ok=True)
    evid = EVID / f"a25-agent-runtime-deploy-{ts}.md"
    env_vars = {k: v for k, v in {
        "FV_BACKEND_BASE": args.backend_base, "INTERNAL_AUDIENCE": args.backend_base,
        "ADAPTER_MODEL": os.environ.get("ADAPTER_MODEL", "gemini-3.8-flash"),
        "GOOGLE_GENAI_USE_VERTEXAI": "TRUE",
        # The adapter's reasoning model is served from the global endpoint even though the
        # Runtime itself is in asia-south1 (documented cross-endpoint note, decision log D2).
        "GOOGLE_CLOUD_LOCATION": os.environ.get("ADAPTER_MODEL_LOCATION", "global"),
    }.items() if v}
    try:
        remote = agent_engines.create(
            app, requirements=["google-cloud-aiplatform[adk,agent_engines]>=1.80", "google-adk==2.15.1",
                               "requests==2.*", "google-auth==2.*"],
            display_name="FieldVoice Enterprise adapter", env_vars=env_vars,
            description="Draft-capable, execution-restricted FieldVoice adapter",
            service_account=os.environ.get("ADAPTER_SA", f"fv-adapter@{args.project}.iam.gserviceaccount.com"),
            min_instances=0, max_instances=1)
        name = remote.resource_name if hasattr(remote, "resource_name") else remote.api_resource.name
        evid.write_text(f"# A25 Agent Runtime deploy\nstatus: DEPLOYED (Agent Runtime only; not yet registered in "
                        f"Gemini Enterprise)\nutc: {ts}\nresource_name: {name}\nlocation: {args.location}\n"
                        f"model: {plan['model']}\napproval_ref: {args.approval_ref}\n")
        print("DEPLOYED:", name)
        print("evidence:", evid)
        return 0
    except Exception as e:  # record exact error as BLOCKED
        evid.write_text(f"# A25 Agent Runtime deploy\nstatus: BLOCKED\nutc: {ts}\nlocation: {args.location}\n"
                        f"error: {type(e).__name__}: {str(e)[:1500]}\napproval_ref: {args.approval_ref}\n")
        print("BLOCKED:", type(e).__name__, str(e)[:300], file=sys.stderr)
        print("evidence:", evid)
        return 1


if __name__ == "__main__":
    sys.exit(main())
