"""Independent replay from original inputs. No policy imports or solver calls."""
import argparse
from pathlib import Path

from backend.simulation import DT, EPS, SLOTS, Plan, clock
from backend.validation import Violation, verify, within

from .models import CASES, Audit, Inputs, Report


def check_plans(inputs: Inputs, plans: dict[str, Plan], kw: float, *, common: bool) -> Audit:
    required = CASES if common else CASES[:1]
    name = "复核"
    try:
        if set(plans) != set(required) or (common and inputs.normal_only):
            raise Violation("计划与要求的情景集合不一致")
        event = inputs.invitation
        if not 0 < kw <= event.request_kw + EPS:
            raise Violation("承诺超出邀约范围")
        if kw < event.request_kw - EPS:
            units = round(kw / event.step_kw)
            if not event.can_reduce or units < 1 or abs(kw - event.step_kw * units) > EPS:
                raise Violation("违反足额或减量步长规则")
        metrics = {}
        for name in required:
            s, p = inputs.scenario(name), plans[name]
            if set(p.vehicles_kw) != {o.id for o in s.orders}:
                raise Violation("订单编号不匹配")
            for t in SLOTS:
                load = s.base_kw[t] + sum(v[t] for v in p.vehicles_kw.values())
                expected = max(0., load - s.pv_kw[t] - p.discharge_kw[t])
                within(t, "grid_kw 并网购电", p.grid_kw[t], expected, expected, "kW")
                if t in event.slots:
                    reserved = sum(r.kw for r in event.reservations if r.start <= t < r.end)
                    within(t, "逐段净削减", event.baseline_kw - p.grid_kw[t] - reserved,
                           kw, event.baseline_kw, "kW")
                    within(t, "扣除调峰调频后的放电", p.discharge_kw[t] - reserved,
                           kw, s.battery.discharge_kw, "kW")
            metrics[name] = verify(s, p, "B")  # includes independent ASAP order checks
            reference = plans[CASES[0]]
            for field in ("charge_kw", "discharge_kw", "energy_kwh"):
                for t, (x, y) in enumerate(zip(getattr(p, field), getattr(reference, field))):
                    if abs(x - y) > EPS:
                        raise Violation(f"{clock(t)} {field} 偏离共用储能计划")
    except Violation as exc:
        return Audit(passed=False, detail=f"{name} · {exc}")
    return Audit(passed=True, detail=f"{len(metrics)} 景逐段复核通过", metrics=metrics)


def audit_report(report: Report) -> Audit:
    if report.digest != report.inputs.digest() or any(
        (p.revision, p.digest, p.plan_id) != (report.revision, report.digest, report.plan_id)
        for p in report.proposals
    ):
        raise Violation("输入摘要或提案版本不一致")
    if len(report.rounds) != 2 or report.recommended_kw is None:
        raise Violation("没有可确认的共用方案")
    first, final = report.rounds
    if (first.version, final.version) != (1, 2):
        raise Violation("方案版本不一致")
    roles = [(p.version, p.role) for p in report.proposals]
    if roles != [(1, "预测"), (1, "电网"), (1, "调度"), (1, "风控"), (1, "总管"),
                 (2, "调度"), (2, "风控"), (2, "总管")]:
        raise Violation("缺少角色提案或轮次不一致")
    for i, proposal in enumerate(report.proposals, start=1):
        if (proposal.sequence != i or any(parent < 1 or parent >= i for parent in proposal.parents)
                or (proposal.version == 2 and proposal.previous_veto != first.review.veto)):
            raise Violation(f"第 {i} 条提案的上游记录不一致")
    if report.grid.invitation != report.inputs.invitation or set(report.forecast.samples) != set(CASES):
        raise Violation("邀约或情景不一致")
    reservations = report.inputs.invitation.reservations
    for t, value in enumerate(report.grid.reserved_kw):
        expected = sum(r.kw for r in reservations if t in r.slots)
        within(t, "reserved_kw 上调预留", value, expected, expected, "kW")
    if abs(sum(report.grid.reserved_kw) * DT - report.grid.reserved_kwh) > EPS:
        raise Violation("上调预留电量不一致")
    for name, sample in report.forecast.samples.items():
        if sample.scenario != report.inputs.scenario(name):
            raise Violation(f"{name} 输入不一致")
    if (first.scope != "normal" or first.kw != report.inputs.invitation.request_kw
            or final.scope != "common" or report.recommended_kw != final.kw
            or not final.review.complete or set(final.review.cases) != set(CASES)
            or final.review.veto or not final.review.common.feasible
            or not all(c.feasible for c in final.review.cases.values())):
        raise Violation("建议、轮次或风控结论不一致")
    for r in report.rounds:
        if r.error and not r.plans and r.scope == "normal" and not r.audit.passed:
            continue
        checked = check_plans(report.inputs, r.plans, r.kw, common=r.scope == "common")
        if not checked.passed:
            raise Violation(checked.detail)
        if r.error or checked != r.audit:
            raise Violation("复核状态或指标不一致")
    return checked


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="独立复算日前建议，不读取服务状态")
    parser.add_argument("file", type=Path)
    args = parser.parse_args()
    try:
        run = Report.model_validate_json(args.file.read_bytes())
        result = audit_report(run)
    except ValueError as exc:
        parser.exit(1, f"未通过：{exc}\n")
    print(f"{run.plan_id} · {run.recommended_kw:g} kW · {result.detail}")
    for case, m in result.metrics.items():
        print(f"{case} 购电 {m.purchased_kwh:g} kWh，峰值 {m.peak_kw:g} kW，电费 {m.cost:.2f} 元")
