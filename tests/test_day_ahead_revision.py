"""Exercise request validation through FastAPI, including races with report publication."""
import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from math import copysign
from threading import Barrier, Event
from uuid import UUID, uuid4

import httpx
import pytest

from backend.api import app
from backend.day_ahead import api
from backend.day_ahead.audit import audit_report
from backend.day_ahead.models import Report, example
from backend.validation import Violation


def post(path, **body):
    async def send():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url="http://testserver/api/day-ahead/") as client:
            return await client.post(path, json=body)
    return asyncio.run(send())


def select(key, report, index=0, previous=0):
    ref = dict(**key, plan_id=report["plan_id"], digest=report["digest"])
    item = report["candidates"][index]
    result = post("select", **ref, candidate_id=item["candidate_id"],
                  candidate_digest=item["candidate_digest"], previous_number=previous)
    assert result.status_code == 200
    return dict(**ref, selected=result.json(), action="确认")


def proposal():
    key = post("sessions").json()
    data = example().model_dump(mode="json")
    report = post("run", **key, inputs=data).json()
    key["revision"] = report["revision"]
    choice = select(key, report)
    return key, data, choice


@pytest.mark.parametrize("field,value,error", [
    ("port", "P01", "端口 P01 占用冲突"), ("id", "EV-01", "订单编号不能重复")])
@pytest.mark.parametrize("revise_first", [False, True])
def test_failed_run_revokes_previous_choice_and_allows_correction(field, value, error, revise_first):
    key, data, old = proposal()
    if revise_first:
        key = post("revise", **key).json()
    original = data["extra"][field]
    data["extra"][field] = value
    rejected = post("run", **key, inputs=data)
    assert rejected.status_code == 422 and error in rejected.json()["detail"]
    assert post("decide", **old).status_code == 409
    state = api.sessions[UUID(key["session"])]
    assert state.latest is None and state.decision is None and state.revision == key["revision"]

    data["extra"][field] = original
    new = post("run", **key, inputs=data).json()
    assert new["revision"] == key["revision"] + 1
    assert new["digest"] == old["digest"] and new["plan_id"] != old["plan_id"]
    old["revision"] = new["revision"]
    assert post("decide", **old).status_code == 409
    assert post("decide", **{**old, "plan_id": new["plan_id"]}).status_code == 409
    key.update(revision=new["revision"])
    assert post("decide", **select(key, new)).status_code == 200


def test_stale_or_unattributable_requests_do_not_revoke_a_current_plan():
    key, data, choice = proposal()
    other, _, other_choice = proposal()
    data["extra"]["port"] = "P01"
    for bad in ({}, {"session": key["session"]}, {"revision": 1},
                {**key, "revision": 0}, {**key, "revision": 2}, {**key, "revision": True},
                {**key, "revision": "1"}, {**key, "session": str(uuid4())}, {**key, "session": "bad"}):
        assert post("run", **bad, inputs=data).status_code in (409, 422)
    assert post("run", **key).status_code == 422
    assert post("revise", **key, inputs=data).status_code == 422
    assert post("decide", **{**other_choice, **key}).status_code == 409
    assert post("run", **other, inputs=data).status_code == 422
    assert post("decide", **other_choice).status_code == 409
    assert post("decide", **choice).status_code == 200
    recorded = api.sessions[UUID(key["session"])].decision
    assert post("run", **key, inputs=data).status_code == 422
    assert post("decide", **choice).status_code == 409
    assert api.sessions[UUID(key["session"])].decision == recorded


@pytest.mark.parametrize("current", [True, False])
def test_concurrent_failed_run_only_cancels_matching_publication(monkeypatch, current):
    key, data, old = proposal()
    entered, release = Event(), Event()
    coordinate = api.coordinate

    def paused(inputs, revision):
        entered.set()
        assert release.wait(10)
        return coordinate(inputs, revision)

    monkeypatch.setattr(api, "coordinate", paused)
    with ThreadPoolExecutor(1) as pool:
        pending = pool.submit(post, "run", **key, inputs=data)
        try:
            assert entered.wait(5)
            assert post("decide", **old).status_code == 409
            if current:
                key["revision"] += 1
            assert post("run", **key, inputs={}).status_code in (409, 422)
        finally:
            release.set()
        response = pending.result(timeout=5)
    state = api.sessions[UUID(key["session"])]
    assert state.decision is None
    if current:
        assert response.status_code == 409 and state.latest is None
        assert post("run", **key, inputs=data).status_code == 200
    else:
        assert response.status_code == 200 and state.latest.plan_id == response.json()["plan_id"]


def test_failed_run_racing_confirmation_preserves_only_a_prior_decision():
    key, data, old = proposal()
    data["extra"]["id"] = "EV-01"
    ready = Barrier(2, timeout=5)

    def submit(path, body):
        ready.wait()
        return post(path, **body).status_code

    with ThreadPoolExecutor(2) as pool:
        invalid = pool.submit(submit, "run", {**key, "inputs": data})
        confirm = pool.submit(submit, "decide", old)
        assert invalid.result() == 422
        status = confirm.result()
    assert status in (200, 409)
    state = api.sessions[UUID(key["session"])]
    assert state.latest is None and (state.decision is not None) == (status == 200)
    assert post("decide", **old).status_code == 409


def test_stream_and_selected_candidate_lock():
    key = post("sessions").json()
    data = example().model_dump(mode="json")
    stream = post("stream", **key, inputs=data)
    assert stream.headers["content-type"].startswith("text/event-stream")
    events = [block.splitlines() for block in stream.text.strip().split("\n\n")]
    assert [e[0] for e in events] == ["event: started"] + ["event: proposal"]*10 + ["event: report"]
    report = json.loads(events[-1][1][6:])
    assert [json.loads(e[1][6:]) for e in events[1:-1]] == report["proposals"]
    key.update(revision=report["revision"])
    ref = dict(**key, plan_id=report["plan_id"], digest=report["digest"])
    assert post("decide", **ref, action="确认").status_code == 409
    a, b = report["candidates"]
    assert post("select", **ref, candidate_id=a["candidate_id"],
                candidate_digest=b["candidate_digest"], previous_number=0).status_code == 409
    first = select(key, report)
    other = select(key, report, 1, 1)
    final = select(key, report, 0, 2)
    assert post("select", **ref, candidate_id=b["candidate_id"],
                candidate_digest=b["candidate_digest"], previous_number=1).status_code == 409
    for stale in (first, other, {**final, "selected": {**final["selected"], "candidate_digest": "stale"}}):
        assert post("decide", **stale).status_code == 409
    decision = post("decide", **final).json()
    assert decision["selected"] == final["selected"] and "session" not in decision
    assert post("decide", **final).status_code == 409
    assert post("select", **ref, candidate_id=b["candidate_id"],
                candidate_digest=b["candidate_digest"], previous_number=3).status_code == 409
    report = api.sessions[UUID(key["session"])].latest.model_dump(mode="json")
    assert audit_report(Report.model_validate(report)).passed
    report["selected"] = other["selected"]
    with pytest.raises(Violation, match="人工决定"):
        audit_report(Report.model_validate(report))


@pytest.mark.parametrize("endpoint", ["run", "stream"])
def test_signed_zero_request_has_one_digest_and_canonical_output(endpoint):
    digests = []
    for zero in (0.0, -0.0):
        key = post("sessions").json()
        data = example().model_dump(mode="json")
        data["site"]["pv_kw"][0] = zero
        response = post(endpoint, **key, inputs=data)
        assert response.status_code == 200
        submitted = json.loads(response.request.content)["inputs"]["site"]["pv_kw"][0]
        assert copysign(1, submitted) == copysign(1, zero)
        report = (response.json() if endpoint == "run" else
                  json.loads(response.text.split("event: report\ndata: ")[1]))
        assert copysign(1, report["inputs"]["site"]["pv_kw"][0]) == 1
        assert all(copysign(1, sample["scenario"]["pv_kw"][0]) == 1
                   for sample in report["forecast"]["samples"].values())
        digests.append(report["digest"])

        key.update(revision=report["revision"])
        assert select(key, report)["selected"]["number"] == 1
        choice = select(key, report, 1, 1)
        assert post("decide", **choice).status_code == 200
        confirmed = api.sessions[UUID(key["session"])].latest
        assert confirmed.summary.selected_kw == confirmed.summary.confirmed_kw == 3
        assert audit_report(confirmed).passed
    assert digests[0] == digests[1]


def test_stream_422_revokes_active_and_inflight(monkeypatch):
    key, data, choice = proposal()
    assert post("stream", **key, inputs={}).status_code == 422
    assert post("decide", **choice).status_code == 409
    entered, release = Event(), Event()
    negotiate = api.negotiate

    def paused(inputs, revision):
        for item in negotiate(inputs, revision):
            if isinstance(item, Report):
                entered.set()
                assert release.wait(10)
            yield item

    monkeypatch.setattr(api, "negotiate", paused)
    with ThreadPoolExecutor(1) as pool:
        pending = pool.submit(post, "stream", **key, inputs=data)
        try:
            assert entered.wait(5)
            key["revision"] += 1
            assert post("stream", **key, inputs={}).status_code == 422
        finally:
            release.set()
        response = pending.result(timeout=5)
    assert "event: invalidated" in response.text and "event: report" not in response.text
    assert api.sessions[UUID(key["session"])].latest is None

@pytest.mark.parametrize("action", [None, "确认", "退回", "拒绝"])
def test_decision_summary_is_bound_to_chosen_plan(action):
    key = post("sessions").json()
    report = post("run", **key, inputs=example().model_dump(mode="json")).json()
    assert report["summary"] == dict(initial_recommended_kw=4, selected_kw=None,
                                     decision_status="待选择", confirmed_kw=None)
    key.update(revision=report["revision"])
    choice = select(key, report, 1)
    if action:
        assert post("decide", **{**choice, "action": action}).status_code == 200
    result = api.sessions[UUID(key["session"])].latest
    assert result.summary.model_dump() == dict(initial_recommended_kw=4, selected_kw=3,
                                                decision_status=action or "待确认",
                                                confirmed_kw=3 if action == "确认" else None)
    assert result.recommended_kw == 4 and "待人工选择" not in result.reason
    assert audit_report(result).passed
    for field, value in (("initial_recommended_kw", 3), ("selected_kw", 4),
                         ("confirmed_kw", 4), ("decision_status", "待选择")):
        raw = result.model_dump(mode="json")
        raw["summary"][field] = value
        with pytest.raises(Violation, match="summary"):
            audit_report(Report.model_validate(raw))
