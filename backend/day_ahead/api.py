"""Single-process, in-memory review sessions. No execution or submission adapters."""
from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime, timezone
from threading import Lock
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException
from pydantic import Field

from backend.simulation import Frozen

from .audit import audit_report
from .manager import coordinate
from .models import Inputs, Report, example

router = APIRouter(prefix="/api/day-ahead")


class Revision(Frozen):
    session: UUID
    revision: int = Field(strict=True, ge=0)


class RunRequest(Revision):
    inputs: Inputs


class Choice(Revision):
    plan_id: str
    digest: str
    action: Literal["确认", "退回", "拒绝"]


class Decision(Choice):
    recorded_at: str


@dataclass
class Session:
    revision: int = 0
    latest: Report | None = None
    decision: Decision | None = None


# A page holds its own history. Keep only the latest authority per session here.
sessions: OrderedDict[UUID, Session] = OrderedDict()
lock = Lock()


def current(key: Revision) -> Session:
    state = sessions.get(key.session)
    if state is None or key.revision != state.revision:
        raise HTTPException(409, "会话或修订号已失效，请刷新页面")
    sessions.move_to_end(key.session)
    return state


@router.get("/example")
def defaults() -> Inputs:
    return example()


@router.post("/sessions")
def create() -> Revision:
    key = Revision(session=uuid4(), revision=0)
    with lock:
        if len(sessions) >= 64:
            sessions.popitem(last=False)
        sessions[key.session] = Session()
    return key


@router.post("/revise")
def revise(key: Revision) -> Revision:
    with lock:
        state = current(key)
        state.revision += 1
        state.latest = state.decision = None
        return Revision(session=key.session, revision=state.revision)


@router.post("/run")
def run(request: RunRequest) -> Report:
    key = revise(request)  # even a same-input rerun supersedes the last report
    report = coordinate(request.inputs, key.revision)
    with lock:
        current(key).latest = report  # never publish a stale computation
    return report


@router.post("/decide")
def decide(choice: Choice) -> Decision:
    with lock:
        state = current(choice)
        report = state.latest
        if (not report or state.decision or report.revision != choice.revision
                or report.plan_id != choice.plan_id or report.digest != choice.digest):
            raise HTTPException(409, "方案已失效或已有决定")
        if choice.action == "确认":
            try:
                audit_report(report)
            except ValueError as exc:
                raise HTTPException(409, f"不可确认：{exc}") from exc
        state.decision = Decision(**choice.model_dump(), recorded_at=datetime.now(timezone.utc).isoformat())
        return state.decision
