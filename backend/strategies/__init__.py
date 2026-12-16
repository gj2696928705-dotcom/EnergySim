"""Rule-based charging and a shared MILP for strategies B and C."""
from __future__ import annotations

from ortools.linear_solver import pywraplp

from backend.simulation import DT, EPS, N, SLOTS, Plan, Scenario, clock

Solver = pywraplp.Solver
ASAP = dict[str, list[float]]


class Unavailable(Exception):
    def __init__(self, status: str, message: str):
        super().__init__(message)
        self.status = status


def immediate(s: Scenario) -> ASAP:
    vehicles = {}
    for order in s.orders:
        left = order.demand_kwh
        profile = []
        for t in SLOTS:
            power = min(order.limit(t), left / DT)
            left = max(0, left - power * DT)
            profile.append(power)
        if left > EPS:
            raise Unavailable("infeasible", f"{order.id}（{order.port}）"
                              f"{clock(order.arrival)}–{clock(order.departure)} "
                              f"最多可交付 {order.demand_kwh - left:g} kWh，"
                              f"需求 {order.demand_kwh:g} kWh，缺少 {left:g} kWh")
        vehicles[order.id] = profile
    return vehicles


def check_supply(s: Scenario, fixed: ASAP | None, standby: bool) -> None:
    """Necessary conditions only. C may move EV load, so test base demand alone."""
    b = s.battery
    upper = b.kwh(b.initial_soc)
    for t in SLOTS:
        ev = {k: v[t] for k, v in (fixed or {}).items() if v[t] > EPS}
        net = s.base_kw[t] + sum(ev.values()) - s.pv_kw[t]
        available = 0 if standby else min(
            b.discharge_kw, max(0, upper - b.kwh(b.min_soc)) * b.eta_discharge / DT)
        missing = net - s.grid_limit_kw[t] - available
        if missing > EPS:
            ids = "、".join(ev) if ev else "基础负荷"
            raise Unavailable("infeasible", f"{clock(t)}–{clock(t + 1)} {ids}，"
                              f"并网限额 {s.grid_limit_kw[t]:g} kW，功率缺口 {missing:g} kW")
        if not standby:
            upper += DT * (min(max(0, -net), b.charge_kw) * b.eta_charge
                           - max(0, net - s.grid_limit_kw[t]) / b.eta_discharge)
            upper = min(upper, b.kwh(b.max_soc))
    if upper < b.kwh(b.final_soc) - EPS:
        raise Unavailable("infeasible", f"24:00 储能最多剩余 {upper:g} kWh，"
                          f"日末要求 {b.kwh(b.final_soc):g} kWh")


def baseline(s: Scenario, fixed: ASAP) -> Plan:
    check_supply(s, fixed, standby=True)
    b = s.battery
    if abs(b.kwh(b.initial_soc - b.final_soc)) > EPS:
        raise Unavailable("infeasible", "储能待机无法改变日末电量，请核对日初与日末 SOC")
    net = [s.base_kw[t] + sum(v[t] for v in fixed.values()) - s.pv_kw[t] for t in SLOTS]
    return Plan(vehicles_kw=fixed, grid_kw=[max(x, 0) for x in net],
                curtailed_kw=[max(-x, 0) for x in net],
                charge_kw=[0] * N, discharge_kw=[0] * N,
                energy_kwh=[b.kwh(b.initial_soc)] * (N + 1))


def solver_status(code: int, elapsed_ms: int, limit_ms: int, s: Scenario) -> str:
    if code == Solver.OPTIMAL:
        return "optimal"
    if code == Solver.FEASIBLE:
        return "feasible"
    if code == Solver.INFEASIBLE:
        ids = "、".join(o.id for o in s.orders) or "无车辆"
        raise Unavailable("infeasible", "并网限额、充电窗口与储能约束无法同时满足。"
                          f"本场景订单：{ids}。尚未定位最小冲突集。")
    if code == Solver.NOT_SOLVED and elapsed_ms >= limit_ms:
        raise Unavailable("timeout", "超时未找到方案")
    raise Unavailable("error", f"SCIP 未能完成求解，返回码 {code}")


def optimize(s: Scenario, fixed: ASAP | None, limit_ms: int = 10_000) -> tuple[str, Plan]:
    check_supply(s, fixed, standby=False)
    model = Solver.CreateSolver("SCIP")
    if model is None:
        raise Unavailable("error", "未加载 SCIP 求解器")
    model.SetTimeLimit(limit_ms)
    b = s.battery
    energy = [model.NumVar(b.kwh(b.min_soc), b.kwh(b.max_soc), f"E{i}") for i in range(N + 1)]
    model.Add(energy[0] == b.kwh(b.initial_soc))
    model.Add(energy[-1] == b.kwh(b.final_soc))
    vehicles = {}
    for i, order in enumerate(s.orders):
        row = []
        for t in SLOTS:
            lo, hi = (0, order.limit(t)) if fixed is None else (fixed[order.id][t],) * 2
            row.append(model.NumVar(lo, hi, f"v{i}_{t}"))
        model.Add(model.Sum(row) * DT == order.demand_kwh)
        vehicles[order.id] = row

    grid, charge, discharge, curtail = [], [], [], []
    for t in SLOTS:
        net_base = s.base_kw[t] - s.pv_kw[t]
        ev = [row[t] for row in vehicles.values()]
        # Tight slot-specific bounds for the two mutually exclusive flow directions.
        surplus = max(0, -net_base - sum(v.lb() for v in ev))
        deficit = max(0, net_base + sum(v.ub() for v in ev))
        g = model.NumVar(0, min(deficit, s.grid_limit_kw[t]), f"grid{t}")
        d = model.NumVar(0, min(deficit, b.discharge_kw), f"out{t}")
        c = model.NumVar(0, min(surplus, b.charge_kw), f"in{t}")
        w = model.NumVar(0, surplus, f"waste{t}")
        model.Add(g + d - c - w == net_base + model.Sum(ev))
        if surplus and deficit:
            buy = model.BoolVar(f"deficit{t}")
            model.Add(g + d <= deficit * buy)
            model.Add(c + w <= surplus * (1 - buy))
        model.Add(energy[t + 1] == energy[t] + DT * (c * b.eta_charge - d / b.eta_discharge))
        grid.append(g)
        charge.append(c)
        discharge.append(d)
        curtail.append(w)
    # Only the relative tariffs matter for dispatch. Uniformly tiny costs can
    # fall below SCIP's numerical tolerances. Divide before multiplying so the
    # largest coefficient is one, and omit the common positive time factor.
    # An all-zero day still has a zero objective. Billing uses the original s.
    scale = max(s.price) or 1.0
    model.Minimize(model.Sum(grid[t] * (s.price[t] / scale) for t in SLOTS))
    code = model.Solve()
    status = solver_status(code, model.WallTime(), limit_ms, s)

    def values(row):
        # Strip only solver round-off. A substantive negative value must fail validation.
        return [max(0.0, x) if x >= -EPS else x for x in (v.solution_value() for v in row)]

    return status, Plan(vehicles_kw={k: values(v) for k, v in vehicles.items()},
                        grid_kw=values(grid), charge_kw=values(charge),
                        discharge_kw=values(discharge), curtailed_kw=values(curtail),
                        energy_kwh=values(energy))
