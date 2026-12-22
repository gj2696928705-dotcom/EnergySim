"""Independent capacity replay from station inputs, without the forecast or dispatch policies."""
from math import floor, fsum

from backend.simulation import DT, EPS, N, SLOTS, clock
from backend.validation import Violation

from .models import CASES, Exposure, Inputs, Report, Sample


def _equal(path: str, reported: float, expected: float) -> None:
    if abs(reported - expected) > EPS:
        raise Violation(f"{path} 实际 {reported:.10g}，复算 {expected:.10g}")


def _net(inputs: Inputs, name: str, sample: Sample) -> list[float] | None:
    """Rebuild locked, immediate order delivery before checking exported forecast curves."""
    site = inputs.scenario(name)
    path = f"forecast.samples.{name}"
    if sample.scenario != site:
        raise Violation(f"{path}.scenario 输入不一致")
    net = [site.base_kw[t] - site.pv_kw[t] for t in SLOTS]
    if any(o.demand_kwh > (o.departure - o.arrival) * DT * min(o.vehicle_kw, o.port_kw) + EPS
           for o in site.orders):
        if not sample.error or sample.vehicles_kw or sample.net_kw:
            raise Violation(f"{path} 订单无法交付，预测状态不符")
        return None
    if sample.error or set(sample.vehicles_kw) != {o.id for o in site.orders}:
        raise Violation(f"{path}.vehicles_kw 订单集合不符")
    for order in site.orders:
        remaining = order.demand_kwh
        for t in SLOTS:
            power = min(order.limit(t), remaining / DT)
            _equal(f"{path}.vehicles_kw.{order.id}[{t}]", sample.vehicles_kw[order.id][t], power)
            net[t] += power
            remaining = max(0., remaining - power * DT)
    if len(sample.net_kw) != N:
        raise Violation(f"{path}.net_kw 应有 {N} 段")
    for t in SLOTS:
        _equal(f"{path}.net_kw[{t}]", sample.net_kw[t], net[t])
    return net


def _capacity(inputs: Inputs, rows: list[list[float] | None], reserved: list[float],
              kw: float) -> dict[str, float]:
    """Intersect per-slot charging and discharging ranges before integrating energy."""
    site, event = inputs.site, inputs.invitation
    b = site.battery
    needed = kw * event.hours
    if any(row is None for row in rows):
        return dict(surplus_kwh=0., available_kwh=0., required_kwh=needed, gap_kwh=needed,
                    power_limit_kw=0., limit_kw=0., feasible=False)

    bands = list(zip(*(row for row in rows if row is not None)))
    high = [max(band) for band in bands]
    surplus = [max(0., -p) for p in high[:event.start]]
    charge = fsum(min(p, b.charge_kw) for p in surplus) * DT
    stored = min(charge * b.eta_charge, b.kwh(b.max_soc - b.initial_soc))
    # Besides other services the battery must cover demand above the fixed baseline.
    prior = {t: reserved[t] + max(0., high[t] - event.baseline_kw) for t in event.slots}
    available = max(0., stored * b.eta_discharge - fsum(prior.values()) * DT)
    power = min(event.baseline_kw, min(min(b.discharge_kw, min(bands[t])) - prior[t]
                                      for t in event.slots))
    grid_ok = all(high[t] - (prior[t] + kw if t in prior else 0.) <= site.grid_limit_kw[t] + EPS
                  for t in SLOTS)
    limit = max(0., min(power, available / event.hours)) if grid_ok else 0.
    gap = max(0., needed - available)
    return dict(surplus_kwh=fsum(surplus) * DT, available_kwh=available, required_kwh=needed,
                gap_kwh=gap, power_limit_kw=max(0., power), limit_kw=limit,
                feasible=gap <= EPS and kw <= limit + EPS)


def _check(path: str, actual: Exposure, expected: dict[str, float]) -> None:
    for field, value in expected.items():
        _equal(f"{path}.{field}", getattr(actual, field), value)
    if bool(actual.reason) == actual.feasible:
        raise Violation(f"{path}.reason 与可行性不一致")


def check_risk(report: Report) -> None:
    inputs, forecast = report.inputs, report.forecast
    event, b = inputs.invitation, inputs.site.battery
    names = CASES[:1] if inputs.normal_only else CASES
    if set(forecast.samples) != set(names):
        raise Violation("forecast.samples 情景集合与输入不一致")
    _equal("forecast.initial_kwh", forecast.initial_kwh, b.kwh(b.initial_soc))
    _equal("forecast.charge_limit_kw", forecast.charge_limit_kw, b.charge_kw)
    _equal("forecast.discharge_limit_kw", forecast.discharge_limit_kw, b.discharge_kw)
    nets = {name: _net(inputs, name, forecast.samples[name]) for name in names}
    reserved = [fsum(r.kw for r in event.reservations if t in r.slots) for t in SLOTS]
    for t in SLOTS:
        _equal(f"{clock(t)} reserved_kw[{t}]", report.grid.reserved_kw[t], reserved[t])
    _equal("grid.reserved_kwh", report.grid.reserved_kwh, fsum(reserved) * DT)

    target = event.request_kw
    for i, row in enumerate(report.rounds):
        path = f"第 {i+1} 轮 rounds[{i}]"
        if i == 2:
            offers = [p.opinion.offer for p in report.proposals if p.opinion.offer]
            if len(offers) != 1 or not report.rounds[0].review.veto:
                raise Violation("备选缺少驳回或调度参数")
            target = round(target - offers[0].reduce_steps * event.step_kw, 12)
        _equal(f"{path}.kw", row.kw, target)
        review = row.review
        path += ".review"
        if set(review.cases) != set(names):
            raise Violation(f"{path}.cases 情景集合不一致，应为 {'、'.join(names)}")
        complete = names == CASES
        if review.complete != complete:
            raise Violation(f"{path}.complete 与输入不一致")
        veto = not complete
        for name, net in nets.items():
            case = _capacity(inputs, [net], reserved, target)
            _check(f"{path}.cases.{name}", review.cases[name], case)
            veto |= not case["feasible"]
        common = _capacity(inputs, list(nets.values()), reserved, target)
        _check(f"{path}.common", review.common, common)
        veto |= not common["feasible"]
        if bool(review.veto) != veto:
            raise Violation(f"{path}.veto 与复算结论不一致")
        if i == 0 and veto and len(report.rounds) > 1:
            units = floor((common["limit_kw"] + 1e-9) / event.step_kw)
            if not complete or not event.can_reduce or units < 1:
                raise Violation(f"{path} 无合规的重算量")
            target = round(units * event.step_kw, 12)
