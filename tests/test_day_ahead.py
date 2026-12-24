import asyncio
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from backend.api import app
from backend.day_ahead import api, policies
from backend.day_ahead.audit import audit_report, check_plans
from backend.day_ahead.manager import coordinate
from backend.day_ahead.models import CASES, Inputs, Report, example
from backend.simulation import Plan
from backend.validation import Violation, verify


@pytest.fixture
def data():
    return example().model_dump(mode="json")


def simulate(data):
    return coordinate(Inputs.model_validate(data), 1)


def test_four_cases_and_one_shared_replay(data):
    report = simulate(data)
    assert report.recommended_kw == 4
    normal, shared, alternate = report.rounds
    assert [(c.kw, c.margin_kwh) for c in report.candidates] == [(4, .1), (3, 2.1)]
    assert alternate.audit.passed and not alternate.review.veto
    assert alternate.plans["正常"].grid_kw[72:80] == pytest.approx([7]*8)
    p = normal.plans["正常"]
    assert normal.kw == 8 and normal.audit.passed and normal.review.veto
    assert p.charge_kw[44:48] == pytest.approx([20] * 4)
    assert p.discharge_kw[72:81] == pytest.approx([8] * 8 + [.8])
    for name, surplus, available, cap, gap, delivered in zip(
            CASES, [60, 55, 15, 10], [16.2, 16.2, 12.15, 8.1],
            [8.1, 8.1, 6.075, 4.05], [0, 0, 3.85, 7.9], [40, 45, 40, 45]):
        risk = normal.review.cases[name]
        assert risk.feasible == (gap == 0)
        assert [risk.surplus_kwh, risk.available_kwh, risk.limit_kw, risk.required_kwh,
                risk.gap_kwh] == pytest.approx([surplus, available, cap, 16, gap])
        plan, metrics = shared.plans[name], shared.audit.metrics[name]
        assert (plan.charge_kw, plan.discharge_kw, plan.energy_kwh) == (
            shared.plans["正常"].charge_kw, shared.plans["正常"].discharge_kw, shared.plans["正常"].energy_kwh)
        assert len(plan.grid_kw) == 96 and len(plan.energy_kwh) == 97
        assert plan.charge_kw == pytest.approx([0]*48 + [5]*8 + [0]*40)
        assert plan.discharge_kw == pytest.approx([0]*72 + [4]*8 + [.4] + [0]*15)
        assert plan.grid_kw[72:80] == pytest.approx([6]*8)
        assert plan.energy_kwh[56] == pytest.approx(15)
        assert plan.energy_kwh[-1] == pytest.approx(6)
        assert [metrics.peak_kw, metrics.purchased_kwh, metrics.cost, sum(metrics.delivered_kwh.values())
                ] == pytest.approx([30, 241.9, 174.28, delivered])
    assert all(p.digest == report.digest and p.plan_id == report.plan_id
               and p.revision == report.revision and all(i < p.sequence for i in p.parents)
               for p in report.proposals)
    assert all(p.previous_veto == normal.review.veto for p in report.proposals if p.version == 2)
    assert audit_report(Report.model_validate_json(report.model_dump_json())).passed


@pytest.mark.parametrize("request_kw,reduce,expected", [
    (8, False, None), (4, False, 4), (5, False, None), (5, True, 4), (3, True, 3)])
def test_rules(data, request_kw, reduce, expected):
    data["invitation"].update(request_kw=request_kw, can_reduce=reduce)
    report = simulate(data)
    assert report.recommended_kw == expected
    assert report.rounds[0].review.cases[CASES[-1]].feasible == (request_kw <= 4)
    assert len(report.rounds) == (1 if expected is None else 3 if request_kw > expected else 2)


@pytest.mark.parametrize("low,cap,expected", [(16, 5.265, 5), (14, 3.24, 3), (10, 0, None)])
def test_low_pv(data, low, cap, expected):
    data["low_pv_kw"][44:56] = [low]*12
    report = simulate(data)
    assert report.rounds[0].review.common.limit_kw == pytest.approx(cap)
    assert report.recommended_kw == expected


def test_step_order_and_window(data):
    data["invitation"]["step_kw"] = 1.5
    assert simulate(data).recommended_kw == 3
    data["extra"].update(vehicle_kw=2, port_kw=2, demand_kwh=2)
    assert simulate(data).recommended_kw == 4.5
    data["invitation"].update(start=68, end=72)
    assert simulate(data).recommended_kw == 8
    data["invitation"].update(start=24, end=28)
    assert simulate(data).recommended_kw is None  # midday energy cannot be borrowed


@pytest.mark.parametrize("power,end,kw,expected", [(4.1, 73, .1, 3), (20, 80, 1, 2)])
def test_simultaneous_upward_reserves(data, power, end, kw, expected):
    data["site"]["battery"]["discharge_kw"] = power
    data["invitation"]["reservations"] = [
        dict(service=service, start=72, end=end, kw=kw, kwh=kw*(end-72)/4)
        for service in ("调峰", "调频")]
    report = simulate(data)
    assert report.recommended_kw == expected
    assert report.rounds[1].plans["正常"].discharge_kw[72] == pytest.approx(expected + 2*kw)
    assert audit_report(report).passed
    data["invitation"]["reservations"][0]["kwh"] = 0
    with pytest.raises(ValidationError, match="预留"):
        simulate(data)


def test_port_occupied_to_departure_and_unique_ids(data):
    data["extra"]["port"] = "P01"
    with pytest.raises(ValidationError, match="端口 P01"):
        simulate(data)
    data["extra"].update(arrival=64, departure=68)
    assert simulate(data).recommended_kw is not None
    data["extra"]["id"] = "EV-01"
    with pytest.raises(ValidationError, match="编号不能重复"):
        simulate(data)


def test_move_energy_and_isolate_corruption(data):
    report = simulate(data)
    plans = report.rounds[1].plans
    p = plans["正常"].model_dump(mode="json")
    p["discharge_kw"][72:74] = [3, 5]
    p["grid_kw"][72:74] = [7, 5]
    p["energy_kwh"][73] += .25 / .9
    moved = Plan.model_validate(p)
    verify(report.inputs.site, moved, "B")
    assert sum(10-g for g in moved.grid_kw[72:80]) * .25 == 8
    result = check_plans(report.inputs, {**plans, "正常": moved}, 4, common=True)
    assert not result.passed and "18:00 逐段净削减" in result.detail
    p = plans["正常"].model_dump(mode="json")
    p["grid_kw"][77] += 1
    plans["正常"] = Plan.model_validate(p)
    with pytest.raises(Violation, match="19:15 grid_kw"):
        audit_report(report)


def test_reject_individually_valid_different_schedule(data):
    report = simulate(data)
    plans = report.rounds[1].plans
    different = policies.dispatch({"正常": report.forecast.samples["正常"]}, report.grid, 4)
    verify(report.inputs.site, different["正常"], "B")
    result = check_plans(report.inputs, {**plans, **different}, 4, common=True)
    assert not result.passed and "偏离共用" in result.detail


def test_export_revision_and_reserve_records(data):
    raw = simulate(data).model_dump(mode="json")
    raw["proposals"][-1]["previous_veto"] = ""
    with pytest.raises(Violation, match="上游记录"):
        audit_report(Report.model_validate(raw))
    raw = simulate(data).model_dump(mode="json")
    raw["grid"]["reserved_kw"][73] = 1
    with pytest.raises(Violation, match="18:15 reserved_kw"):
        audit_report(Report.model_validate(raw))


def test_invalid_planner_no_fallback(monkeypatch, data):
    real = policies.dispatch

    def broken(*args):
        plans = real(*args)
        row = plans["正常"].model_dump(mode="json")
        row["grid_kw"][59] += 1
        plans["正常"] = Plan.model_validate(row)
        return plans

    monkeypatch.setattr(policies, "dispatch", broken)
    report = simulate(data)
    assert not report.recommended_kw and "14:45 grid_kw" in report.reason


def test_session_http(data):
    async def exercise():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url="http://testserver/api/day-ahead/") as client:
            key = (await client.post("sessions")).json()

            async def run():
                response = await client.post("run", json={**key, "inputs": data})
                assert response.status_code == 200
                report = response.json()
                key.update(revision=report["revision"])
                ref = {**key, "digest": report["digest"], "plan_id": report["plan_id"]}
                if report["candidates"]:
                    c = report["candidates"][0]
                    picked = await client.post("select", json={**ref, "previous_number": 0,
                                               "candidate_id": c["candidate_id"],
                                               "candidate_digest": c["candidate_digest"]})
                    assert picked.status_code == 200
                    ref["selected"] = picked.json()
                return {**ref, "action": "确认"}

            old = await run()
            key = (await client.post("revise", json=key)).json()
            assert (await client.post("decide", json=old)).status_code == 409
            a, b = await run(), await run()
            assert a["digest"] == b["digest"] and a["plan_id"] != b["plan_id"]
            for stale in [a, {**a, **key}, {**b, "digest": "bad"}]:
                assert (await client.post("decide", json=stale)).status_code == 409
            assert (await client.post("decide", json=b)).status_code == 200
            assert (await client.post("decide", json=b)).status_code == 409
            data.update(normal_only=True)
            missing = await run()
            assert (await client.post("decide", json=missing)).status_code == 409
            assert (await client.post("decide", json={**missing, "action": "退回"})).status_code == 200
            data.update(normal_only=False)
            data["extra"]["demand_kwh"] = 500
            impossible = await run()
            assert (await client.post("decide", json=impossible)).status_code == 409
            assert (await client.post("decide", json={**impossible, "action": "拒绝"})).status_code == 200
    asyncio.run(exercise())


def test_decision_atomic_and_rechecks_server_plan():
    key = api.create()
    r = api.run(api.RunRequest(**key.model_dump(), inputs=example()))
    ref = dict(session=key.session, revision=r.revision, digest=r.digest, plan_id=r.plan_id)
    selected = api.select(api.Pick(**ref, previous_number=0, candidate_id=r.candidates[1].candidate_id,
                                  candidate_digest=r.candidates[1].candidate_digest))
    choice = api.Choice(**ref, action="确认", selected=selected)
    plans = r.rounds[-1].plans
    saved = plans.pop("仅低光伏")
    with pytest.raises(HTTPException):
        api.decide(choice)
    assert api.sessions[key.session].decision is None
    plans["仅低光伏"] = saved

    def try_decide(_):
        try:
            return api.decide(choice).action
        except HTTPException as exc:
            return exc.status_code
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(try_decide, range(2)))
    assert results.count("确认") == results.count(409) == 1
