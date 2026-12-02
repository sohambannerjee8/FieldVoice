"""Cloud Tasks OIDC worker callbacks. Validated independently of Firebase auth:
Google-signed OIDC token, exact audience, and caller email == TASK_CALLER_SERVICE_ACCOUNT."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from ..workflow import WorkflowError


class ExecuteBody(BaseModel):
    plan_id: str
    retry: bool = False


def build_tasks_router(c) -> APIRouter:
    r = APIRouter(prefix="/internal/tasks")

    def caller(request: Request):
        sa = c.settings.task_caller_sa
        return c.auth.internal(request, [sa] if sa else [])

    @r.post("/execute")
    def execute(body: ExecuteBody, _=Depends(caller)):
        # retry=False always: the queue can only run PENDING/expired-lease actions of an approved plan.
        try:
            wf = c.executor.run_plan(body.plan_id, retry=False)
        except WorkflowError as e:
            raise HTTPException(status_code=e.status, detail={"code": e.code, "message": e.message}) from e
        return {"workflow_id": wf.workflow_id, "state": wf.state.value}

    @r.post("/repair")
    def repair(_=Depends(caller)):
        return {"repaired": c.executor.repair_pending(older_than_s=30)}

    return r
