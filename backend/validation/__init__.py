"""Recompute the physics and the bill directly from a submitted AC power plan."""
from __future__ import annotations

from math import fsum

from backend.simulation import DT, EPS, SLOTS, Frozen, Plan, Scenario, clock


class Violation(ValueError):
    """First counterexample, with a time, device, measured value and constraint."""


def within(t: int, device: str, value: float, lo: float, hi: float, unit: str) -> None:
    if not lo - EPS <= value <= hi + EPS:
        bound = f"{lo:.8g}" if lo == hi else f"[{lo:.8g}, {hi:.8g}]"
        raise Violation(f"{clock(t)} {device} 实际 {value:.8g} {unit}，要求 {bound} {unit}")


class Metrics(Frozen):
    cost: float
    purchased_kwh: float
    peak_kw: float
    utilization: float | None
    delivered_kwh: dict[str, float]
    completed: int
    unmet_kwh: float
    pv_used_kw: tuple[float, ...]
    cumulative_cost: tuple[float, ...]


def verify(s: Scenario, p: Plan, strategy: str = "C") -> Metrics:
    if set(p.vehicles_kw) != {o.id for o in s.orders}:
        raise Violation("车辆功率序列与场景订单编号不一致")
    b = s.battery
    energy = b.kwh(b.initial_soc)
    within(0, "储能日初", p.energy_kwh[0], energy, energy, "kWh")
    delivered = {o.id: 0.0 for o in s.orders}
    bills, used = [], []
    cost = 0.0
    for t in SLOTS:
        load = s.base_kw[t]
        for order in s.orders:
            power = p.vehicles_kw[order.id][t]
            limit = order.limit(t)
            within(t, order.id, power, 0, limit, "kW")
            if strategy in ("A", "B"):
                expected = min(limit, max(0, (order.demand_kwh - delivered[order.id]) / DT))
                within(t, order.id + " 随到随充", power, expected, expected, "kW")
            load += power
            delivered[order.id] += DT * power

        grid, curtail = p.grid_kw[t], p.curtailed_kw[t]
        charge, discharge = p.charge_kw[t], p.discharge_kw[t]
        pv = s.pv_kw[t]
        deficit, surplus = max(0, load - pv), max(0, pv - load)
        within(t, "并网购电", grid, 0, min(deficit, s.grid_limit_kw[t]), "kW")
        within(t, "弃光", curtail, 0, surplus, "kW")
        within(t, "储能充电", charge, 0, min(b.charge_kw, surplus), "kW")
        within(t, "储能放电", discharge, 0, min(b.discharge_kw, deficit), "kW")
        within(t, "储能待机或互斥", charge + discharge if strategy == "A"
               else min(charge, discharge), 0, 0, "kW")
        within(t, "交流母线功率差", grid + pv + discharge - load - charge - curtail, 0, 0, "kW")

        energy += DT * (charge * b.eta_charge - discharge / b.eta_discharge)
        within(t + 1, "储能电量", energy, b.kwh(b.min_soc), b.kwh(b.max_soc), "kWh")
        within(t + 1, "储能轨迹", p.energy_kwh[t + 1], energy, energy, "kWh")
        cost += grid * s.price[t] * DT
        bills.append(cost)
        used.append(pv - curtail)

    target = b.kwh(b.final_soc)
    within(96, "储能日末", energy, target, target, "kWh")
    for order in s.orders:
        within(order.departure, order.id + " 交付", delivered[order.id],
               order.demand_kwh, order.demand_kwh, "kWh")
    potential = fsum(s.pv_kw)
    return Metrics(cost=cost, purchased_kwh=fsum(p.grid_kw) * DT, peak_kw=max(p.grid_kw),
                   utilization=fsum(used) / potential if potential else None,
                   delivered_kwh=delivered, completed=len(delivered), unmet_kwh=0,
                   pv_used_kw=tuple(used), cumulative_cost=tuple(bills))
