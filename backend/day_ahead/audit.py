"""Independent replay from original inputs. No policy imports or solver calls."""
import argparse
from pathlib import Path

from backend.simulation import EPS, SLOTS, Plan, clock
from backend.validation import Violation, verify, within

from .models import CASES, Audit, Inputs, Report, candidate
from .risk_audit import check_risk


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


def check_trace(report: Report) -> None:
    graph = [
        ("预测", 1, (), "forecast"), ("电网", 1, (), "grid"),
        ("调度", 1, (1, 2), "rounds[0].plans"), ("风控", 1, (3, 1, 2), "rounds[0].review"),
        ("总管", 1, (3, 4), "rounds[1].kw"),
        ("调度", 2, (5, 1, 2), "rounds[1].plans"), ("风控", 2, (6, 1, 2), "rounds[1].review"),
    ]
    if len(report.rounds) == 3:
        graph.extend([("调度", 3, (1, 2, 4, 5, 6, 7), "rounds[2].plans"),
                      ("风控", 3, (8, 1, 2), "rounds[2].review")])
    graph.append(("总管", len(report.rounds), tuple(range(6, len(graph)+1)), "candidates"))
    if len(graph) != len(report.proposals):
        raise Violation("缺少角色提案或轮次不一致")
    fallback = ""
    for i, (p, node) in enumerate(zip(report.proposals, graph), 1):
        if (p.sequence != i or (p.role, p.version, p.parents, p.output_ref) != node
                or p.previous_veto != (report.rounds[0].review.veto if i >= 5 else "")):
            raise Violation(f"第 {i} 条提案的上游记录不一致")
        op = p.opinion
        fallback = fallback or op.fallback
        expected = "本地规则"
        if report.inputs.model_requested:
            expected = "降级为规则" if fallback else "模型 API"
        if op.source != expected or op.fallback != fallback or (fallback and expected == "本地规则"):
            raise Violation(f"第 {i} 条提案的模型开关或降级状态不一致")
        if bool(op.offer) != (p.role == "调度" and p.version == 3):
            raise Violation("备选参数位置不一致")
        if op.offer and (op.action != op.offer.reason or op.value != op.offer.reduce_steps
                         or op.evidence != "从最大档减量步数"
                         or (op.source != "模型 API" and (op.value != 1 or op.action != "增加交付余量"))):
            raise Violation("备选提案与参数不一致")


def audit_report(report: Report) -> Audit:
    if report.digest != report.inputs.digest() or any(
        (p.revision, p.digest, p.plan_id) != (report.revision, report.digest, report.plan_id)
        for p in report.proposals
    ):
        raise Violation("输入摘要或提案版本不一致")
    if report.grid.invitation != report.inputs.invitation:
        raise Violation("grid.invitation 邀约与输入不一致")
    check_risk(report)
    if len(report.rounds) not in (2, 3) or not report.candidates:
        raise Violation("没有可确认的共用方案")
    check_trace(report)
    if (len(report.candidates) != len(report.rounds)-1
            or report.recommended_kw != report.rounds[1].kw):
        raise Violation("候选集合与最大档不一致")
    for version, row in enumerate(report.rounds, 1):
        common = version > 1
        if row.version != version or row.scope != ("common" if common else "normal"):
            raise Violation("方案版本不一致")
        if (row.error and not row.plans and not common and not row.audit.passed
                and not row.review.cases[CASES[0]].feasible):
            continue
        checked = check_plans(report.inputs, row.plans, row.kw, common=common)
        if not checked.passed:
            raise Violation(f"第 {version} 轮 {checked.detail}")
        if row.error or checked != row.audit:
            raise Violation(f"第 {version} 轮 audit 复核状态或指标不一致")
        if common:
            if row.review.veto or not row.review.complete or not row.review.common.feasible:
                raise Violation("候选未通过风控")
            dispatch = next(p for p in report.proposals if p.version == version and p.role == "调度")
            if candidate(row, dispatch, report.inputs.model_requested) != report.candidates[version-2]:
                raise Violation(f"第 {version} 轮候选身份、摘要或采用参数不一致")
    selected, decision = report.selected, report.decision
    if decision and ((decision.revision, decision.plan_id, decision.digest, decision.selected)
                     != (report.revision, report.plan_id, report.digest, selected)
                     or (decision.action == "确认" and not selected)):
        raise Violation("人工决定与选案不一致")
    chosen = None
    if selected:
        for item in report.candidates:
            if (item.candidate_id, item.candidate_digest) == (selected.candidate_id, selected.candidate_digest):
                chosen = report.rounds[item.version-1]
                break
        if chosen is None:
            raise Violation("选案与候选不一致")
    status = decision.action if decision else "待确认" if chosen else "待选择"
    expected_kw = chosen.kw if chosen else None
    summary = report.summary
    if (summary.initial_recommended_kw != report.rounds[1].kw
            or summary.selected_kw != expected_kw or summary.decision_status != status
            or summary.confirmed_kw != (expected_kw if status == "确认" else None)):
        raise Violation("summary 初始建议、选案、决定状态或确认量不一致")
    return (chosen or report.rounds[1]).audit


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="独立复算日前建议，不读取服务状态")
    parser.add_argument("file", type=Path)
    args = parser.parse_args()
    try:
        run = Report.model_validate_json(args.file.read_bytes())
        result = audit_report(run)
    except ValueError as exc:
        parser.exit(1, f"未通过：{exc}\n")
    print(f"修订 {run.revision} · {run.plan_id} · {result.detail}")
    for item in run.candidates:
        mark = "已选" if run.selected and item.candidate_id == run.selected.candidate_id else "候选"
        print(f"{mark} {item.candidate_id} · {item.kw:g} kW · 余量 {item.margin_kwh:g} kWh · "
              f"{item.source} {item.fallback} · {item.candidate_digest}")
    def power(kw):
        return "无" if kw is None else f"{kw:g} kW"

    print(f"初始建议 {power(run.summary.initial_recommended_kw)} · 所选 {power(run.summary.selected_kw)} · "
          f"决定 {run.summary.decision_status} · 最终确认 {power(run.summary.confirmed_kw)}")
    print("已核对输入、风控、计划与选案关联。未核验说明文字、模型意见来源或人工决定真实性。")
    for case, m in result.metrics.items():
        print(f"{case} 购电 {m.purchased_kwh:g} kWh，峰值 {m.peak_kw:g} kW，电费 {m.cost:.2f} 元")
