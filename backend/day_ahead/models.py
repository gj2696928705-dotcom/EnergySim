"""Inputs and immutable messages exchanged by the local policies."""
from __future__ import annotations

import hashlib
import json
from typing import Annotated, Literal, Self

from pydantic import Field, StrictBool, model_validator

from backend.simulation import DT, EPS, N, Frozen, Order, Plan, Power, Scenario, Series, read_scenario
from backend.validation import Metrics

CASES = ("正常", "仅增单", "仅低光伏", "低光伏且增单")
Amount = Annotated[float, Field(strict=True, ge=0.001, le=1_000_000)]


def canonical_zeros(value):
    """Normalize signed float zeros in a JSON tree, as the browser does on download."""
    if isinstance(value, dict):
        return {key: canonical_zeros(item) for key, item in value.items()}
    if isinstance(value, list):
        return [canonical_zeros(item) for item in value]
    return 0.0 if isinstance(value, float) and value == 0.0 else value


def snapshot_digest(payload, *, legacy: bool) -> str:
    # Older reports hashed the float signs exactly as received.
    raw = json.dumps(payload if legacy else canonical_zeros(payload),
                     sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


class Window(Frozen):
    start: int = Field(ge=0, lt=N, strict=True)
    end: int = Field(gt=0, le=N, strict=True)

    @model_validator(mode="after")
    def ordered(self) -> Self:
        if self.end <= self.start:
            raise ValueError("结束时间必须晚于开始时间")
        return self

    @property
    def slots(self):
        return range(self.start, self.end)

    @property
    def hours(self):
        return len(self.slots) * DT


class Reservation(Window):
    service: Literal["调峰", "调频"]
    kw: Power
    kwh: Power

    @model_validator(mode="after")
    def continuous(self) -> Self:
        if abs(self.kw * self.hours - self.kwh) > EPS:
            raise ValueError("仅支持同时满调用的上调预留，电量须为功率乘时长")
        return self


class Invitation(Window):
    baseline_kw: Power
    request_kw: Amount
    step_kw: Amount
    can_reduce: StrictBool
    reservations: tuple[Reservation, ...] = Field(max_length=16)

    @model_validator(mode="after")
    def check_reserves(self) -> Self:
        if any(r.start < self.start or r.end > self.end for r in self.reservations):
            raise ValueError("仅支持完全位于响应窗口内的预留")
        if any(sum(r.kw for r in self.reservations if t in r.slots) > 1_000_000 for t in self.slots):
            raise ValueError("逐段合计预留功率超过输入范围")
        return self


class Inputs(Frozen):
    site: Scenario
    low_pv_kw: Series
    extra: Order
    invitation: Invitation
    normal_only: StrictBool = False
    model_requested: StrictBool = False

    @model_validator(mode="after")
    def check(self) -> Self:
        # Occupancy extends to departure even after a car stops charging.
        self.scenario(CASES[3])
        if any(x > y for x, y in zip(self.low_pv_kw, self.site.pv_kw)):
            raise ValueError("低光伏不能高于正常出力")
        b = self.site.battery
        if b.initial_soc != b.final_soc:
            raise ValueError("日前策略要求日末电量回到日初")
        return self

    def scenario(self, case: str) -> Scenario:
        data = self.site.model_dump()
        if case in (CASES[1], CASES[3]):
            data["orders"] += (self.extra,)
        if case in (CASES[2], CASES[3]):
            data["pv_kw"] = self.low_pv_kw
        return Scenario.model_validate(data)

    def digest(self, *, legacy: bool = False) -> str:
        # Run settings are recorded separately and never change the business input.
        payload = self.model_dump(mode="json", exclude={"model_requested"})
        return snapshot_digest(payload, legacy=legacy)


def example() -> Inputs:
    site = read_scenario()
    return Inputs(site=site, low_pv_kw=[p / 2 for p in site.pv_kw],
                  extra=Order(id="EV-03", port="P03", arrival=44, departure=48,
                              demand_kwh=5, vehicle_kw=5, port_kw=5),
                  invitation=Invitation(start=72, end=80, baseline_kw=10, request_kw=8,
                                        can_reduce=True, step_kw=1, reservations=()))


class Sample(Frozen):
    scenario: Scenario
    vehicles_kw: dict[str, Series]
    net_kw: tuple[float, ...]
    error: str = ""


class Forecast(Frozen):
    issued_at: str
    target_day: str
    source: str
    initial_kwh: float
    charge_limit_kw: float
    discharge_limit_kw: float
    samples: dict[str, Sample]


class GridTerms(Frozen):
    invitation: Invitation
    reserved_kw: Series
    reserved_kwh: float
    settlement: str


class Exposure(Frozen):
    surplus_kwh: float
    available_kwh: float
    required_kwh: float
    gap_kwh: float
    power_limit_kw: float
    limit_kw: float
    feasible: bool
    reason: str


class Review(Frozen):
    cases: dict[str, Exposure]
    common: Exposure
    complete: bool
    veto: str


class Audit(Frozen):
    passed: bool
    detail: str
    metrics: dict[str, Metrics] = Field(default_factory=dict)


class Round(Frozen):
    version: int
    kw: Amount
    scope: Literal["normal", "common"]
    plans: dict[str, Plan]
    error: str
    review: Review
    audit: Audit


Source = Literal["本地规则", "模型 API", "降级为规则"]


class Offer(Frozen):
    reduce_steps: int = Field(strict=True, ge=1, le=1_000_000_000)
    reason: Literal["增加交付余量", "兼顾响应量", "保留更多电量"]


class Opinion(Frozen):
    source: Source
    offer: Offer | None = None
    action: str
    evidence: str
    value: float = Field(strict=True)
    priority: Literal["重点", "常规"]
    fallback: str = ""


class Proposal(Frozen):
    sequence: int
    parents: tuple[int, ...]
    revision: int
    digest: str
    plan_id: str
    version: int
    role: Literal["预测", "电网", "调度", "风控", "总管"]
    basis: str
    result: str
    output_ref: str
    previous_veto: str
    opinion: Opinion


class CandidateRef(Frozen):
    candidate_id: str
    candidate_digest: str


class Candidate(CandidateRef):
    version: int
    kw: Amount
    margin_kwh: float
    reduce_steps: int
    source: Source
    reason: str
    fallback: str


def candidate(row: Round, dispatch: Proposal, model_requested: bool, *, legacy: bool = False) -> Candidate:
    """Bind the business inputs, execution, proposal and all curves to one reference."""
    payload = [dispatch.model_dump(mode="json"), row.model_dump(mode="json"), model_requested]
    opinion = dispatch.opinion
    offer = opinion.offer
    common = row.review.common
    return Candidate(candidate_id=f"C{row.version}-{dispatch.plan_id}",
                     candidate_digest=snapshot_digest(payload, legacy=legacy),
                     version=row.version, kw=row.kw,
                     margin_kwh=canonical_zeros(round(common.available_kwh - common.required_kwh, 10)),
                     reduce_steps=offer.reduce_steps if offer else 0,
                     source=opinion.source if offer else "本地规则",
                     reason=offer.reason if offer else "最大响应量",
                     fallback=opinion.fallback if offer else "")


class Selection(CandidateRef):
    number: int = Field(strict=True, ge=1)


class Decision(Frozen):
    plan_id: str
    digest: str
    revision: int
    selected: Selection | None
    action: Literal["确认", "退回", "拒绝"]
    recorded_at: str


class DecisionSummary(Frozen):
    initial_recommended_kw: Amount | None
    selected_kw: Amount | None
    decision_status: Literal["无可选方案", "待选择", "待确认", "确认", "退回", "拒绝"]
    confirmed_kw: Amount | None


class Report(Frozen):
    summary: DecisionSummary
    candidates: tuple[Candidate, ...]
    selected: Selection | None = None
    decision: Decision | None = None
    revision: int
    digest: str
    plan_id: str
    inputs: Inputs
    forecast: Forecast
    grid: GridTerms
    rounds: tuple[Round, ...]
    proposals: tuple[Proposal, ...]
    recommended_kw: Amount | None
    reason: str
    residual_risk: str
