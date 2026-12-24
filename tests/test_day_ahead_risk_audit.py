"""Verify the exported risk arithmetic independently of agent claims."""
import json
import subprocess
import sys
from copy import deepcopy
from hashlib import sha256

import pytest
from pydantic import ValidationError

from backend.day_ahead import policies
from backend.day_ahead.audit import audit_report
from backend.day_ahead.manager import coordinate
from backend.day_ahead.models import CASES, Inputs, Report, candidate, example
from backend.validation import Violation


def cli(tmp_path, raw):
    path = tmp_path / "report.json"
    path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    return subprocess.run([sys.executable, "-X", "utf8", "-m", "backend.day_ahead.audit", str(path)],
                          capture_output=True, encoding="utf-8", timeout=15)


@pytest.mark.parametrize("index,path,value", [
    (0, "cases.低光伏且增单.gap_kwh", 0),
    (1, "common.limit_kw", 0),
    (0, "cases", {}),
])
def test_cli_identifies_round_and_risk_field(tmp_path, index, path, value):
    raw = coordinate(example(), 1).model_dump(mode="json")
    node = raw["rounds"][index]["review"]
    *keys, field = path.split(".")
    for key in keys:
        node = node[key]
    node[field] = value
    result = cli(tmp_path, raw)
    assert result.returncode == 1
    assert f"第 {index+1} 轮 rounds[{index}].review.{path}" in result.stderr


def test_cli_reports_scope_and_distinguishes_mandatory_rejection(tmp_path):
    raw = coordinate(example(), 1).model_dump(mode="json")
    valid = cli(tmp_path, raw)
    assert valid.returncode == 0 and "模型意见" in valid.stdout
    data = raw["inputs"]
    data["invitation"]["can_reduce"] = False
    rejected = coordinate(Inputs.model_validate(data), 1).model_dump(mode="json")
    result = cli(tmp_path, rejected)
    assert result.returncode == 1 and "没有可确认的共用方案" in result.stderr
    rejected["rounds"][0]["review"]["common"]["required_kwh"] = 0
    assert "rounds[0].review.common.required_kwh" in cli(tmp_path, rejected).stderr


def original_digest(payload):
    return sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


@pytest.mark.parametrize("input_signed", [False, True])
def test_legacy_signed_zero_requires_preserved_inputs_and_candidate_bytes(tmp_path, input_signed):
    raw = coordinate(example(), 1).model_dump(mode="json")
    if input_signed:
        raw["inputs"]["site"]["pv_kw"][0] = -0.0
        for name in CASES[:2]:
            raw["forecast"]["samples"][name]["scenario"]["pv_kw"][0] = -0.0
    raw["digest"] = original_digest({key: value for key, value in raw["inputs"].items()
                                     if key != "model_requested"})
    for proposal in raw["proposals"]:
        proposal["digest"] = raw["digest"]
    for row, dispatch, item in zip(raw["rounds"][1:], (raw["proposals"][5], raw["proposals"][7]), raw["candidates"]):
        row["plans"][CASES[0]]["charge_kw"][0] = -0.0
        item["candidate_digest"] = original_digest([dispatch, row, raw["inputs"]["model_requested"]])
    valid = cli(tmp_path, raw)
    assert valid.returncode == 0, valid.stderr

    mixed = deepcopy(raw)
    report = Report.model_validate(mixed)
    mixed["candidates"][1]["candidate_digest"] = candidate(report.rounds[2], report.proposals[7], False).candidate_digest
    with pytest.raises(Violation, match="候选身份、摘要"):
        audit_report(Report.model_validate(mixed))

    lossy = deepcopy(raw)
    if input_signed:
        lossy["inputs"]["site"]["pv_kw"][0] = 0
    for row in lossy["rounds"][1:]:
        row["plans"][CASES[0]]["charge_kw"][0] = 0
    invalid = cli(tmp_path, lossy)
    expected = "输入摘要" if input_signed else "候选身份、摘要"
    assert invalid.returncode == 1 and expected in invalid.stderr


def test_signed_zero_normalization_does_not_erase_nonzero_changes():
    raw = example().model_dump(mode="json")
    raw["site"]["pv_kw"][0] = 5e-324
    original = coordinate(Inputs.model_validate(raw), 1)
    assert original.inputs.site.pv_kw[0] == 5e-324 and audit_report(original).passed
    altered = original.model_dump(mode="json")
    altered["inputs"]["site"]["pv_kw"][0] = 0.0
    with pytest.raises(Violation, match="输入摘要"):
        audit_report(Report.model_validate(altered))
    altered = original.model_dump(mode="json")
    altered["rounds"][1]["plans"][CASES[0]]["charge_kw"][0] = 5e-324
    with pytest.raises(Violation, match="候选身份、摘要"):
        audit_report(Report.model_validate(altered))


@pytest.mark.parametrize("issued,day,error", [
    ("2026-12-31T15:59:59Z", "2027-01-01", None),
    ("2026-12-31T16:00:00Z", "2027-01-02", None),
    ("2028-02-28T23:59:59+08:00", "2028-02-29", None),
    ("2026-12-31T16:00:00Z", "2027-01-01", "target_day"),
    ("2026-12-31T23:59:59+08:00", "2027-01-02", "target_day"),
    ("2026-12-31T16:00:00", "2027-01-01", "issued_at"),
    ("2026-02-30T12:00:00+08:00", "2026-03-01", "issued_at"),
    ("9999-12-31T23:59:59+08:00", "9999-12-31", "issued_at"),
])
def test_forecast_target_day_uses_beijing_calendar(issued, day, error):
    raw = coordinate(example(), 1).model_dump(mode="json")
    raw["forecast"].update(issued_at=issued, target_day=day)
    report = Report.model_validate(raw)
    if error:
        with pytest.raises(Violation, match=rf"forecast\.{error}"):
            audit_report(report)
    else:
        assert audit_report(report).passed


@pytest.mark.parametrize("index", range(10))
def test_every_proposal_value_is_checked(index):
    raw = coordinate(example(), 1).model_dump(mode="json")
    raw["proposals"][index]["opinion"]["value"] += 1
    with pytest.raises(Violation, match=rf"proposals\[{index}\]\.opinion\.value"):
        audit_report(Report.model_validate(raw))


@pytest.mark.parametrize("value", [True, "1"])
def test_proposal_value_requires_a_json_number(value):
    raw = coordinate(example(), 1).model_dump(mode="json")
    raw["proposals"][2]["opinion"]["value"] = value
    with pytest.raises(ValidationError, match=r"proposals\.2\.opinion\.value"):
        Report.model_validate(raw)


@pytest.mark.parametrize("field,value", [("action", "复查低出力假设"), ("evidence", "偏低峰值 kW")])
def test_opinion_value_is_bound_to_the_role_action_and_evidence(field, value):
    raw = coordinate(example(), 1).model_dump(mode="json")
    raw["proposals"][0]["opinion"][field] = value
    with pytest.raises(Violation, match=rf"proposals\[0\]\.opinion\.{field}"):
        audit_report(Report.model_validate(raw))


@pytest.mark.parametrize("low,limit", [(14, 3.24), (16, 5.265)])
def test_from_original_orders_and_slot_surpluses(monkeypatch, low, limit):
    data = example().model_dump(mode="json")
    data["low_pv_kw"][44:56] = [low] * 12
    report = coordinate(Inputs.model_validate(data), 1)
    monkeypatch.setattr(policies, "exposure", lambda *args: pytest.fail("agent called by auditor"))
    assert report.rounds[0].review.common.limit_kw == pytest.approx(limit)
    assert audit_report(report).passed
    raw = report.model_dump(mode="json")
    # Matching false claims in every round and in the common result must still fail.
    for row in raw["rounds"]:
        row["review"]["cases"][CASES[-1]]["limit_kw"] = 4.05
        row["review"]["common"]["limit_kw"] = 4.05
    with pytest.raises(Violation, match="低光伏且增单.limit_kw"):
        audit_report(Report.model_validate(raw))


@pytest.mark.parametrize("field", [
    "required_kwh", "available_kwh", "surplus_kwh", "power_limit_kw", "feasible"])
def test_mismatched_shared_evidence_after_simultaneous_reservations(field):
    data = example().model_dump(mode="json")
    data["invitation"]["reservations"] = [
        dict(start=72, end=80, service=kind, kw=1, kwh=2) for kind in ("调峰", "调频")]
    report = coordinate(Inputs.model_validate(data), 1)
    assert report.recommended_kw == 2 and audit_report(report).passed
    raw = report.model_dump(mode="json")
    raw["rounds"][1]["review"]["common"][field] = False if field == "feasible" else 99
    with pytest.raises(Violation, match="common." + field):
        audit_report(Report.model_validate(raw))


@pytest.mark.parametrize("field", ["vehicles_kw", "net_kw"])
def test_inconsistent_forecast_curves(field):
    raw = coordinate(example(), 1).model_dump(mode="json")
    sample = raw["forecast"]["samples"]["正常"]
    sample["net_kw"][32] -= 1
    if field == "vehicles_kw":
        sample["vehicles_kw"]["EV-01"][32] -= 1
    with pytest.raises(Violation, match="forecast.samples.正常." + field):
        audit_report(Report.model_validate(raw))


@pytest.mark.parametrize("path,value", [
    ("candidates.1.candidate_id", "unbound"),
    ("candidates.0.candidate_digest", "unbound"),
    ("candidates.1.margin_kwh", 3.1),
    ("rounds.2.review.cases.仅增单.required_kwh", 8),
    ("rounds.2.plans.正常.grid_kw.72", 6),
    ("proposals.7.opinion.offer.reduce_steps", 2),
    ("inputs.model_requested", True),
    ("inputs.invitation.request_kw", 3),
    ("proposals.7.parents", [1, 2]),
])
def test_audit_binds_each_proposal_and_curve(path, value):
    raw = coordinate(example(), 1).model_dump(mode="json")
    node = raw
    *keys, field = path.split(".")
    for key in keys:
        node = node[int(key) if key.isdigit() else key]
    node[int(field) if field.isdigit() else field] = value
    with pytest.raises(Violation):
        audit_report(Report.model_validate(raw))


@pytest.mark.parametrize("low,step,grid,expected", [
    (14, 1, 30, [3, 2]), (16, 1, 30, [5, 4]), (15, 1.5, 30, [3, 1.5]),
    (15, 3, 30, [3]), (15, 5, 30, []), (10, 1, 30, []), (15, 1, 6, [4]),
])
def test_alternative_count_and_grid_floor(low, step, grid, expected):
    data = example().model_dump(mode="json")
    data["low_pv_kw"][44:56] = [low]*12
    data["site"]["grid_limit_kw"][72:80] = [grid]*8
    data["invitation"]["step_kw"] = step
    report = coordinate(Inputs.model_validate(data), 1)
    assert [c.kw for c in report.candidates] == expected
    assert len(report.rounds) == 1 + len(expected)
    if expected:
        assert audit_report(report).passed
