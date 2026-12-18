"""Exercise request validation through FastAPI, including races with report publication."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from uuid import UUID, uuid4

import httpx
import pytest

from backend.api import app
from backend.day_ahead import api
from backend.day_ahead.models import example


def post(path, **body):
    async def send():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url="http://testserver/api/day-ahead/") as client:
            return await client.post(path, json=body)
    return asyncio.run(send())


def proposal():
    key = post("sessions").json()
    data = example().model_dump(mode="json")
    report = post("run", **key, inputs=data).json()
    key["revision"] = report["revision"]
    choice = dict(**key, plan_id=report["plan_id"], digest=report["digest"], action="确认")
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
    assert post("decide", **{**old, "plan_id": new["plan_id"]}).status_code == 200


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
