"""Replaceable offline forecast, grid, dispatch and risk policies."""
from datetime import datetime, timedelta, timezone
from math import fsum

from backend.simulation import DT, EPS, N, SLOTS, Plan, clock
from backend.strategies import Unavailable, immediate

from .models import CASES, Exposure, Forecast, GridTerms, Inputs, Invitation, Review, Sample


def forecast(inputs: Inputs) -> Forecast:
    now = datetime.now(timezone(timedelta(hours=8)))
    b = inputs.site.battery
    samples = {}
    for name in CASES[:1] if inputs.normal_only else CASES:
        s = inputs.scenario(name)
        try:
            vehicles = immediate(s)
        except Unavailable as exc:
            samples[name] = Sample(scenario=s, vehicles_kw={}, net_kw=(), error=str(exc))
            continue
        net = [s.base_kw[t] + sum(v[t] for v in vehicles.values()) - s.pv_kw[t] for t in SLOTS]
        samples[name] = Sample(scenario=s, vehicles_kw=vehicles, net_kw=net)
    return Forecast(issued_at=now.isoformat(timespec="seconds"),
                    target_day=(now.date() + timedelta(days=1)).isoformat(),
                    source="合成曲线与固定订单，低光伏和临时到站为压力假设，无历史精度或概率",
                    initial_kwh=b.kwh(b.initial_soc), charge_limit_kw=b.charge_kw,
                    discharge_limit_kw=b.discharge_kw, samples=samples)


def grid(invitation: Invitation) -> GridTerms:
    reserved = [fsum(r.kw for r in invitation.reservations if t in r.slots) for t in SLOTS]
    return GridTerms(invitation=invitation, reserved_kw=reserved,
                     reserved_kwh=fsum(reserved) * DT, settlement="无结算条款，仅核定响应能力")


def dispatch(samples: dict[str, Sample], terms: GridTerms, kw: float) -> dict[str, Plan]:
    """Charge earliest from shared surplus, discharge through the event, drain any tail."""
    if not samples:
        raise ValueError("无预测样本")
    for case in samples.values():
        if case.error:
            raise ValueError(case.error)
    b = next(iter(samples.values())).scenario.battery
    event = terms.invitation
    nets = [s.net_kw for s in samples.values()]
    charge, discharge = [0.] * N, [0.] * N
    for t in event.slots:
        # Existing services are fully called in the replay. They receive no response credit.
        extra = max(0., max(row[t] for row in nets) - event.baseline_kw)
        discharge[t] = kw + terms.reserved_kw[t] + extra
        if discharge[t] > min(b.discharge_kw, *(row[t] for row in nets)) + EPS:
            raise ValueError(f"{clock(t)} 放电功率不足或发生反送")
    tail = [min(b.discharge_kw, max(0., min(row[t] for row in nets))) for t in SLOTS]
    efficiency = b.eta_charge * b.eta_discharge
    need = fsum(discharge) * DT
    ac_budget = min(b.kwh(b.max_soc - b.initial_soc) * b.eta_discharge,
                    need + fsum(tail[event.end:]) * DT)
    if efficiency == 0:
        raise ValueError("充放效率过低")
    left = ac_budget / efficiency
    for t in range(event.start):
        charge[t] = min(b.charge_kw, max(0., -max(row[t] for row in nets)), max(0., left / DT))
        left -= charge[t] * DT
    remaining = fsum(charge) * DT * efficiency - need
    if remaining < -EPS:
        raise ValueError(f"{clock(event.start)} 前可充余电不足，交流侧缺 {-remaining:.6g} kWh")
    for t in range(event.end, N):
        discharge[t] = min(tail[t], max(0., remaining / DT))
        remaining -= discharge[t] * DT
    energy = [b.kwh(b.initial_soc)]
    for c, d in zip(charge, discharge):
        energy.append(max(0., energy[-1] + DT * (c * b.eta_charge - d / b.eta_discharge)))
    return {
        name: Plan(vehicles_kw=s.vehicles_kw, charge_kw=charge, discharge_kw=discharge,
                   energy_kwh=energy,
                   grid_kw=[max(0., s.net_kw[t] - discharge[t]) for t in SLOTS],
                   curtailed_kw=[max(0., -s.net_kw[t] - charge[t]) for t in SLOTS])
        for name, s in samples.items()
    }


def exposure(samples: list[Sample], terms: GridTerms, kw: float) -> Exposure:
    """Bound a constant response independently of the dispatcher's proposed trajectory."""
    event = terms.invitation
    required = kw * event.hours
    error = next((s.error for s in samples if s.error), "")
    if not samples or error:
        return Exposure(surplus_kwh=0, available_kwh=0, required_kwh=required, gap_kwh=required,
                        power_limit_kw=0, limit_kw=0, feasible=False, reason=error or "无预测样本")
    b = samples[0].scenario.battery
    surplus, captured, extra = 0., 0., 0.
    power = event.baseline_kw
    tight = event.start
    for t in SLOTS:
        lo, hi = min(s.net_kw[t] for s in samples), max(s.net_kw[t] for s in samples)
        grid_cap = min(s.scenario.grid_limit_kw[t] for s in samples)
        if t in event.slots:
            overhead = max(0., hi - event.baseline_kw)
            extra += overhead * DT
            bound = min(lo, b.discharge_kw) - terms.reserved_kw[t] - overhead
            if bound < power:
                power, tight = bound, t
            if hi - overhead - terms.reserved_kw[t] - kw > grid_cap + EPS:
                error = f"{clock(t)} 响应后仍超过并网限额"
        else:
            if hi > grid_cap + EPS and not error:
                error = f"{clock(t)} 固定订单和负荷超过并网限额，本策略不在窗外调峰"
            if t < event.start:
                surplus += max(0., -hi) * DT
                captured += min(b.charge_kw, max(0., -hi)) * DT
    stored = min(captured * b.eta_charge, b.kwh(b.max_soc - b.initial_soc))
    available = max(0., stored * b.eta_discharge - terms.reserved_kwh - extra)
    limit = 0. if error else max(0., min(power, available / event.hours))
    gap = max(0., required - available)
    issues = [error] if error else []
    if gap > EPS:
        issues.append(f"{clock(event.start)}–{clock(event.end)} 需 {required:g} kWh，"
                      f"可用 {available:.8g} kWh，缺 {gap:.8g} kWh")
    if kw > power + EPS:
        issues.append(f"{clock(tight)} 扣除预留后功率上限 {max(0., power):.8g} kW")
    return Exposure(surplus_kwh=surplus, available_kwh=available, required_kwh=required,
                    gap_kwh=gap, power_limit_kw=max(0., power), limit_kw=limit,
                    feasible=not issues and kw <= limit + EPS, reason="，".join(issues))


def review(prediction: Forecast, terms: GridTerms, kw: float) -> Review:
    cases = {name: exposure([s], terms, kw) for name, s in prediction.samples.items()}
    complete = set(cases) == set(CASES)
    common = exposure(list(prediction.samples.values()), terms, kw)
    failures = [f"{name} {case.reason}" for name, case in cases.items() if not case.feasible]
    if not complete:
        failures.append("样本不全，仅作正常提案，不能确认")
    if not common.feasible and not failures:
        failures.append("共用储能计划 " + common.reason)
    return Review(cases=cases, common=common, complete=complete, veto="；".join(failures))
