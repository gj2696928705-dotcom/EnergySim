"""Small tariff and independent post-export audit regressions."""
import json
import math
import sys

import pytest

from backend.compare import compare
from backend.simulation import Scenario, read_scenario
from backend.validation.__main__ import main as audit_cli


def with_changes(**changes):
    return Scenario.model_validate({**read_scenario().model_dump(), **changes})


def scaled(factor):
    return with_changes(price=[p * factor for p in read_scenario().price])


def check_money(actual, expected):
    # A fixed epsilon of 1e-6 would even accept zero for a 1e-7 yuan bill.
    assert actual == pytest.approx(expected, rel=1e-12, abs=0.0)


@pytest.mark.parametrize("factor", [1.0, 0.003, 1e-6, 1e-8, 5e-9, 1e-9, 1e-15, 1e5])
def test_positive_tariff_scaling(factor):
    source = scaled(factor)
    run = compare(source)
    assert run.scenario.price == source.price
    for key, bill, purchased in (("A", 184, 250), ("B", 164.56, 233.8), ("C", 132.56, 193.8)):
        result = run.results[key]
        assert result.status == ("rule" if key == "A" else "optimal")
        raw_bill = math.fsum(g * p / 4 for g, p in zip(result.plan.grid_kw, source.price))
        check_money(result.metrics.cost, bill * factor)
        check_money(result.metrics.cumulative_cost[-1], raw_bill)
        check_money(result.savings, (184 - bill) * factor)
        check_money(result.savings_rate, (184 - bill) / 184)
        assert result.metrics.purchased_kwh == pytest.approx(purchased, abs=1e-8)


@pytest.mark.parametrize("prices,expected", [
    ([0] * 96, (0, 0, 0)),
    ([0.003] * 96, (0.75, 0.7014, 0.5814)),
    ([0.003, *read_scenario().price[1:]], (183.0075, 163.5675, 131.5675)),
])
def test_zero_and_fractional_tariffs(prices, expected):
    results = compare(with_changes(price=prices)).results
    for key, cost in zip("ABC", expected):
        result = results[key]
        assert result.status == ("rule" if key == "A" else "optimal")
        check_money(result.metrics.cost, cost)
        check_money(result.savings, expected[0] - cost)
        if expected[0]:
            check_money(result.savings_rate, (expected[0] - cost) / expected[0])
        else:
            assert result.savings_rate is None


@pytest.fixture
def audit(tmp_path, monkeypatch, capsys):
    # Exercise argument parsing, JSON reloading and the exit code, not just a helper.
    def check(scenario, run, *options, error=None):
        source = tmp_path / "source.json"
        output = tmp_path / "run.json"
        source.write_text(scenario.model_dump_json(), encoding="utf-8")
        output.write_text(json.dumps(run), encoding="utf-8")
        monkeypatch.setattr(sys, "argv", ["audit", str(output), "--input", str(source), *options])
        status = audit_cli()
        text = capsys.readouterr().out
        assert status == int(error is not None), text
        if error:
            assert error in text
    return check


@pytest.mark.parametrize("field,value", [("savings", 999), ("savings_rate", 0.99)])
def test_tampering_one_derived_value_fails(audit, field, value):
    s = read_scenario()
    run = compare(s).model_dump(mode="json")
    audit(s, run)
    run["results"]["C"][field] = value
    audit(s, run, error="C." + field)


@pytest.mark.parametrize("field", ["cost", "cumulative_cost", "savings", "savings_rate"])
def test_tiny_tampering_fails(audit, field):
    s = scaled(1e-9)
    run = compare(s).model_dump(mode="json")
    audit(s, run)
    c = run["results"]["C"]
    if field == "cumulative_cost":
        c["metrics"][field][95] += 1e-12
    elif field == "cost":
        c["metrics"][field] += 1e-12
    else:
        c[field] += 1e-12
    audit(s, run, error=field)


def test_zero_reference_requires_number_and_null(audit):
    s = scaled(0)
    run = compare(s).model_dump(mode="json")
    audit(s, run)
    c = run["results"]["C"]
    c["savings_rate"] = 0
    audit(s, run, error="C.savings_rate")
    c.update(savings_rate=None, savings=None)
    audit(s, run, error="C.savings")
    c["savings"] = 1e-18
    audit(s, run, error="C.savings")


def test_no_valid_reference_never_allows_savings(audit):
    s = with_changes(grid_limit_kw=[10] * 96)
    run = compare(s).model_dump(mode="json")
    a, b, c = (run["results"][key] for key in "ABC")
    assert a["status"] == b["status"] == "infeasible" and c["status"] == "optimal"
    assert c["savings"] is None and c["savings_rate"] is None
    audit(s, run, error="缺少可复算的计划")
    audit(s, run, "--allow-partial")
    for result, field, label in ((a, "savings", "A"), (c, "savings", "C"), (c, "savings_rate", "C")):
        result[field] = 0
        audit(s, run, "--allow-partial", error=label + "." + field)
        result[field] = None
