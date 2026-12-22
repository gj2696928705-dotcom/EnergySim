"""Single-process, in-memory review sessions. No execution or submission adapters."""
from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime, timezone
from threading import Lock
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import Field, ValidationError

from backend.simulation import Frozen

from .audit import audit_report
from .manager import coordinate, negotiate
from .models import CandidateRef, Decision, Inputs, Report, Selection, example

router = APIRouter(prefix="/api/day-ahead")


class Revision(Frozen):
    session: UUID
    revision: int = Field(strict=True, ge=0)


class RunRequest(Revision):
    inputs: Inputs


class RunRef(Revision):
    plan_id: str
    digest: str


class Pick(RunRef, CandidateRef):
    previous_number: int = Field(strict=True, ge=0)


class Choice(RunRef):
    selected: Selection | None = None
    action: Literal["确认", "退回", "拒绝"]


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


def advance(key: Revision) -> Session:
    with lock:
        current(key)
        state = Session(revision=key.revision + 1)
        sessions[key.session] = state
        return state


def invalidate_failed_run(body: object) -> None:
    """FastAPI rejects invalid inputs before run(). Keep the revision usable for correction."""
    if not isinstance(body, dict) or "inputs" not in body:
        return
    try:
        key = Revision(session=body.get("session"), revision=body.get("revision"))
    except ValidationError:
        return
    with lock:
        state = sessions.get(key.session)
        if state and state.revision == key.revision:
            # Replacing the state also revokes a computation still running at this revision.
            sessions[key.session] = Session(revision=key.revision, decision=state.decision)


@router.post("/revise")
def revise(key: Revision) -> Revision:
    return Revision(session=key.session, revision=advance(key).revision)


def publish(request: RunRequest, state: Session, report: Report) -> Report:
    with lock:
        if sessions.get(request.session) is not state:
            raise HTTPException(409, "计算期间输入已变更，方案已失效")
        state.latest = report
    return report


@router.post("/run")
def run(request: RunRequest) -> Report:
    state = advance(request)
    return publish(request, state, coordinate(request.inputs, state.revision))


@router.post("/stream")
def stream(request: RunRequest) -> StreamingResponse:
    state = advance(request)

    def events():
        yield f'event: started\ndata: {{"revision":{state.revision}}}\n\n'
        try:
            for item in negotiate(request.inputs, state.revision):
                if isinstance(item, Report):
                    publish(request, state, item)
                    yield f"event: report\ndata: {item.model_dump_json()}\n\n"
                else:
                    with lock:
                        if sessions.get(request.session) is not state:
                            raise HTTPException(409)
                    yield f"event: proposal\ndata: {item.model_dump_json()}\n\n"
        except HTTPException:
            yield 'event: invalidated\ndata: {}\n\n'

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


def latest(ref: RunRef) -> tuple[Session, Report]:
    state = current(ref)
    report = state.latest
    if (not report or state.decision or report.revision != ref.revision
            or report.plan_id != ref.plan_id or report.digest != ref.digest):
        raise HTTPException(409, "方案已失效或已有决定")
    return state, report


def recheck(report: Report):
    try:
        audit_report(report)
    except ValueError as exc:
        raise HTTPException(409, f"不可确认：{exc}") from exc


@router.post("/select")
def select(pick: Pick) -> Selection:
    with lock:
        state, report = latest(pick)
        if (report.selected.number if report.selected else 0) != pick.previous_number:
            raise HTTPException(409, "选案已变更")
        selected = Selection(candidate_id=pick.candidate_id, candidate_digest=pick.candidate_digest,
                             number=pick.previous_number + 1)
        item = next((c for c in report.candidates if c.candidate_id == pick.candidate_id
                     and c.candidate_digest == pick.candidate_digest), None)
        if not item:
            raise HTTPException(409, "候选与当前方案不匹配")
        summary = report.summary.model_copy(update={"selected_kw": item.kw, "decision_status": "待确认"})
        updated = report.model_copy(update={"selected": selected, "summary": summary})
        recheck(updated)
        state.latest = updated
        return selected


@router.post("/decide")
def decide(choice: Choice) -> Decision:
    with lock:
        state, report = latest(choice)
        if choice.selected != report.selected:
            raise HTTPException(409, "当前选案不匹配")
        decision = Decision(**choice.model_dump(exclude={"session"}),
                            recorded_at=datetime.now(timezone.utc).isoformat())
        summary = report.summary.model_copy(update={
            "decision_status": choice.action,
            "confirmed_kw": report.summary.selected_kw if choice.action == "确认" else None,
        })
        updated = report.model_copy(update={"decision": decision, "summary": summary})
        if choice.action == "确认":
            recheck(updated)
        state.latest = updated
        state.decision = decision
        return decision
