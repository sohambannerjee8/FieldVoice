"""Dispatch of approved action plans.

Cloud mode: enqueue a Cloud Task (OIDC as the fv-tasks SA, audience = service URL) that calls
/internal/tasks/execute. If enqueue fails, the dispatch intent stays PENDING in Firestore and the
plan is executed inline once (labeled), and /internal/tasks/repair resumes anything left over.
Mock mode: inline only. Execution itself is always idempotent and plan-authorized.
"""
from __future__ import annotations

import datetime as dt
import json
import logging

from .workflow import DISPATCH

log = logging.getLogger("fieldvoice.dispatch")


class InlineDispatcher:
    kind = "inline"

    def __init__(self, executor):
        self.executor = executor

    def dispatch(self, plan_id: str) -> str:
        self.executor.run_plan(plan_id)
        return "inline"


class CloudTasksDispatcher:
    kind = "cloud_tasks"

    def __init__(self, executor, store, project: str, location: str, queue: str, target_base: str,
                 caller_sa: str, audience: str, client=None):
        self.executor, self.store = executor, store
        self.parent = f"projects/{project}/locations/{location}/queues/{queue}"
        self.url = target_base.rstrip("/") + "/internal/tasks/execute"
        self.caller_sa, self.audience = caller_sa, audience
        if client is None:
            from google.cloud import tasks_v2
            client = tasks_v2.CloudTasksClient()
        self.client = client

    def _mark(self, plan_id: str, status: str, **extra) -> None:
        def fn(t):
            d = t.get(DISPATCH, plan_id) or {"plan_id": plan_id}
            if d.get("status") == "DONE":
                return
            d.update({"status": status, "updated_at": self.executor.clock.now().astimezone(dt.timezone.utc).isoformat(),
                      **extra})
            t.set(DISPATCH, plan_id, d)
        self.store.run_transaction(fn)

    def dispatch(self, plan_id: str) -> str:
        task = {
            "name": f"{self.parent}/tasks/plan-{plan_id}",  # deterministic: duplicate enqueue is rejected
            "http_request": {
                "http_method": "POST", "url": self.url,
                "headers": {"Content-Type": "application/json"},
                "body": json.dumps({"plan_id": plan_id}).encode(),
                "oidc_token": {"service_account_email": self.caller_sa, "audience": self.audience},
            },
            "dispatch_deadline": {"seconds": 300},
        }
        try:
            self.client.create_task(parent=self.parent, task=task)
            self._mark(plan_id, "ENQUEUED", via="cloud_tasks")
            return "cloud_tasks"
        except Exception as e:  # AlreadyExists = already enqueued (idempotent); others -> inline fallback
            if type(e).__name__ == "AlreadyExists":
                return "cloud_tasks_existing"
            log.warning("cloud tasks enqueue failed (%s); running inline", type(e).__name__)
            self._mark(plan_id, "PENDING", enqueue_error=type(e).__name__)
            self.executor.run_plan(plan_id)
            return "inline_fallback"
