import asyncio

import httpx
import pytest
from pydantic import ValidationError

from backend.api import app
from backend.compare import compare
from backend.simulation import Plan, Scenario, read_scenario
from backend.strategies import Solver, Unavailable, solver_status
from backend.validation import Violation, verify


@pytest.fixture
def source():
    return read_scenario().model_dump(mode="json")


@pytest.fixture(scope="module")
def sunny():
    return compare(read_scenario())


@pytest.mark.parametrize("key,cost,imported,peak,ratio", [
    ("A", 184.00, 250, 30, 1 / 3),
    ("B", 164.56, 233.8, 30, 5 / 9),
    ("C", 132.56, 193.8, 10, 1),
])
def test_golden(sunny, key, cost, imported, peak, ratio):
    r = sunny.results[key]
    assert r.status == ("rule" if key == "A" else "optimal")
    m, p = r.metrics, r.plan
    assert [m.cost, m.purchased_kwh, m.peak_kw, m.utilization] == pytest.approx(
        [cost, imported, peak, ratio])
    assert m.completed == 2 and m.unmet_kwh == 0
    assert list(m.delivered_kwh.values()) == pytest.approx([20, 20])
    assert len(p.energy_kwh) == 97
    assert p.energy_kwh[0] == pytest.approx(6)
    assert p.energy_kwh[-1] == pytest.approx(6)
    assert len(m.pv_used_kw) == len(p.grid_kw) == 96
    assert r.savings == pytest.approx(184 - cost)
    assert r.savings_rate == pytest.approx((184 - cost) / 184)
    if key == "B":
        assert p.vehicles_kw == sunny.results["A"].plan.vehicles_kw


def run(data):
    return compare(Scenario.model_validate(data)).results


def test_early_departure_recalculates(source, sunny):
    source["orders"][0]["departure"] = 44
    data = compare(Scenario.model_validate(source))
    assert sunny.fingerprint != data.fingerprint
    assert data.results["C"].metrics.cost == pytest.approx(148.56)
    assert not any(data.results["C"].plan.vehicles_kw["EV-01"][44:])


def test_impossible_window(source):
    source["orders"][0]["departure"] = 36
    for r in run(source).values():
        assert r.status == "infeasible" and r.metrics is None and r.savings is None
        assert "EV-01" in r.message and "最多可交付 10 kWh" in r.message


def test_zero_solar_and_zero_tariff(source):
    source["pv_kw"] = [0] * 96
    source["price"] = [0] * 96
    for r in run(source).values():
        assert r.metrics.utilization is None
        assert sum(r.plan.charge_kw) == sum(r.plan.discharge_kw) == 0
        assert r.savings_rate is None and r.savings == 0


def test_discharge_cannot_fake_a_cheaper_plan(source, sunny):
    source["battery"]["initial_soc"] = source["battery"]["final_soc"] = 0.5
    p = sunny.results["A"].plan.model_dump(mode="json")
    p["grid_kw"][95] -= 9
    p["discharge_kw"][95] = 9
    p["energy_kwh"] = [15] * 96 + [12.5]
    with pytest.raises(Violation, match="24:00 储能日末.*12.5.*15"):
        verify(Scenario.model_validate(source), Plan.model_validate(p))


def test_uncovered_load(source):
    source["grid_limit_kw"][3] = 7
    for r in run(source).values():
        assert r.status == "infeasible"
        assert "00:45" in r.message and "功率缺口 3 kW" in r.message


def test_only_joint_feasible(source):
    source["grid_limit_kw"] = [10] * 96
    results = run(source)
    assert results["A"].status == results["B"].status == "infeasible"
    assert results["C"].status == "optimal" and results["C"].savings is None


def test_port_limit_and_partial_slot(source):
    source["orders"][0].update(port_kw=6, demand_kwh=2)
    r = run(source)
    assert list(r["A"].plan.vehicles_kw["EV-01"][32:35]) == [6, 2, 0]
    assert r["C"].metrics.delivered_kwh["EV-01"] == pytest.approx(2)
    source["orders"][0]["port_kw"] = 0
    assert "最多可交付 0" in run(source)["A"].message


def test_ambiguous_pv_regime(source):
    source["pv_kw"][44:56] = [18] * 12
    c = run(source)["C"]
    assert c.status == "optimal"
    for t in range(96):
        a = c.plan.grid_kw[t] + c.plan.discharge_kw[t]
        b = c.plan.charge_kw[t] + c.plan.curtailed_kw[t]
        assert min(a, b) < 1e-6


def test_no_storage_or_orders(source):
    source["battery"]["capacity_kwh"] = 0
    source["orders"] = []
    for r in run(source).values():
        assert r.metrics.cost == pytest.approx(152)
        assert r.metrics.completed == 0 and sum(r.plan.energy_kwh) == 0


@pytest.mark.parametrize("field,t,amount,detail", [
    ("charge_kw", 0, 1, "储能充电"),
    ("discharge_kw", 44, 1, "储能放电"),
    ("grid_kw", 5, -1, "交流母线功率差"),
    ("energy_kwh", 3, 1, "储能轨迹"),
    ("curtailed_kw", 43, 1, "弃光"),
])
def test_counterfeit_power(sunny, field, t, amount, detail):
    p = sunny.results["A"].plan.model_dump(mode="json")
    p[field][t] += amount
    with pytest.raises(Violation, match=detail):
        verify(sunny.scenario, Plan.model_validate(p))


def test_first_slot_one_kw_shortfall_on_copy(sunny):
    original = sunny.results["A"].plan
    copy = original.model_dump(mode="json")
    assert copy["grid_kw"][0] == 10
    copy["grid_kw"][0] = 9
    with pytest.raises(Violation, match="00:00 交流母线功率差 实际 -1 kW，要求 0 kW"):
        verify(sunny.scenario, Plan.model_validate(copy), "A")
    assert original.grid_kw[0] == 10


def test_reject_input(source):
    source["orders"][0]["port"] = "P02"
    with pytest.raises(ValidationError, match="占用冲突"):
        Scenario.model_validate(source)
    source["orders"][0]["arrival"] = 33.5
    source["price"].pop()
    source["battery"]["eta_charge"] = 0
    with pytest.raises(ValidationError) as e:
        Scenario.model_validate(source)
    assert len(e.value.errors()) == 3


def test_timeout_labels_not_confused_with_infeasible():
    s = read_scenario()
    assert solver_status(Solver.FEASIBLE, 999, 999, s) == "feasible"
    with pytest.raises(Unavailable, match="超时未找到方案") as exc:
        solver_status(Solver.NOT_SOLVED, 1001, 1000, s)
    assert exc.value.status == "timeout"
    with pytest.raises(Unavailable) as exc:
        solver_status(Solver.ABNORMAL, 1001, 1000, s)
    assert exc.value.status == "error"


def test_api_round_trip():
    async def check():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url="http://testserver") as client:
            s = (await client.get("/api/example")).json()
            first = (await client.post("/api/compare", json=s)).json()
            assert first["results"]["C"]["metrics"]["cost"] == pytest.approx(132.56)
            s2 = (await client.post("/api/validate", json=first["scenario"])).json()
            assert first == (await client.post("/api/compare", json=s2)).json()
            s2["base_kw"] = [-10] * 96
            error = await client.post("/api/compare", json=s2)
            assert error.status_code == 422 and "base_kw" in error.json()["detail"]
    asyncio.run(check())


def test_api_tariff_error_contract_and_array_size(source):
    async def check():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url="http://testserver") as client:
            spec = (await client.get("/openapi.json")).json()
            source["price"][0] = -1
            for path in ("/api/validate", "/api/compare"):
                response = spec["paths"][path]["post"]["responses"]["422"]
                ref = response["content"]["application/json"]["schema"]["$ref"]
                schema = spec["components"]["schemas"][ref.split("/")[-1]]
                assert schema["properties"]["detail"]["type"] == "string"
                res = await client.post(path, json=source)
                msg = res.json()["detail"]
                assert res.status_code == 422 and isinstance(msg, str)
                assert "price[0]" in msg and "-1" in msg and "95" not in msg
            source["price"] = source["price"][1:]
            short = await client.post("/api/validate", json=source)
            assert short.status_code == 422 and "实际 95 点" in short.json()["detail"]
    asyncio.run(check())


def test_no_solar_no_orders_means_no_grid_charging(source):
    source["pv_kw"] = [0] * 96
    source["orders"] = []
    result = compare(Scenario.model_validate(source))
    assert "禁止电网充储" in result.scope
    assert "仅余光充储" in app.openapi()["paths"]["/api/compare"]["post"]["description"]
    for key in "BC":
        item = result.results[key]
        assert item.status == "optimal"
        assert item.metrics.cost == pytest.approx(176)
        assert item.metrics.utilization is None
        assert item.plan.charge_kw == item.plan.discharge_kw == (0.0,) * 96
        assert item.plan.energy_kwh == (6.0,) * 97
