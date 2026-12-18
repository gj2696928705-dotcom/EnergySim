"""Synchronous, bounded negotiation. All references point into one exportable report."""
from math import floor
from uuid import uuid4

from backend.simulation import clock

from . import policies
from .advisor import Advisor, Options
from .audit import check_plans
from .models import CASES, Audit, Inputs, Proposal, Report, Round


def coordinate(inputs: Inputs, revision: int) -> Report:
    digest, plan_id = inputs.digest(), uuid4().hex
    messages: list[Proposal] = []
    rounds: list[Round] = []
    previous = ""
    advisor = Advisor(inputs.model_requested)

    def publish(role, parents, basis, result, ref, options: Options, version=1):
        sequence = len(messages) + 1
        opinion = advisor.propose(role, version, options, [messages[i-1].opinion.action for i in parents])
        messages.append(Proposal(sequence=sequence, parents=parents, revision=revision,
                                 digest=digest, plan_id=plan_id, version=version, role=role,
                                 basis=basis, result=result, output_ref=ref, previous_veto=previous,
                                 opinion=opinion))
        return sequence

    prediction = policies.forecast(inputs)
    f = publish("预测", (), prediction.source,
                f"预测 {prediction.target_day} 共 {len(prediction.samples)} 景，"
                f"初始电量 {prediction.initial_kwh:g} kWh", "forecast",
                {"核对压力样本覆盖": ("样本数", len(prediction.samples)),
                 "复查低出力假设": ("偏低峰值 kW", max(inputs.low_pv_kw)),
                 "复查临时到站假设": ("增单 kWh", inputs.extra.demand_kwh)})
    terms = policies.grid(inputs.invitation)
    event = terms.invitation
    g = publish("电网", (), terms.settlement,
                f"{clock(event.start)}–{clock(event.end)} 邀约 {event.request_kw:g} kW，"
                f"预留 {terms.reserved_kwh:g} kWh，" +
                (f"可按 {event.step_kw:g} kW 步长减量" if event.can_reduce else "必须足额"), "grid",
                {"核对基线": ("基线 kW", event.baseline_kw),
                 "排查重复承诺": ("上调预留 kWh", terms.reserved_kwh),
                 "核对邀约规模": ("邀约 kW", event.request_kw)})

    def attempt(kw, common, parents):
        version = len(rounds) + 1
        ref = f"rounds[{version - 1}]"
        samples = prediction.samples if common else {
            k: s for k, s in prediction.samples.items() if k == CASES[0]}
        plans, error = {}, ""
        try:
            plans = policies.dispatch(samples, terms, kw)
        except ValueError as exc:
            error = str(exc)
        d = publish("调度", parents, "取各景逐段共有余电" if common else "按正常日锁定订单",
                    f"{kw:g} kW · " + (error or f"提交 {len(plans)} 景计划"), ref + ".plans",
                    {"复核计划覆盖": ("已生成计划数", len(plans)),
                     "检查逐段放电目标": ("拟削减 kW", kw)}, version)
        review = policies.review(prediction, terms, kw)
        audit = (Audit(passed=False, detail=error) if error else
                 check_plans(inputs, plans, kw, common=common))
        rounds.append(Round(version=version, kw=kw, scope="common" if common else "normal",
                            plans=plans, error=error, review=review, audit=audit))
        risk = publish("风控", (d, f, g), f"扣除同窗预留，核算 {len(review.cases)} 景功率与电量",
                       review.veto or f"共用上限 {review.common.limit_kw:.6g} kW",
                       ref + ".review",
                       {"追查能量缺口" if review.veto else "核对剩余裕度":
                            ("可用减需求 kWh", review.common.available_kwh - review.common.required_kwh),
                        "排查功率瓶颈": ("功率上限 kW", review.common.power_limit_kw),
                        "复查缺失情景": ("缺景数", len(CASES) - len(review.cases))}, version)
        return rounds[-1], (d, risk)

    first, parents = attempt(event.request_kw, False, (f, g))
    risk = first.review
    previous = risk.veto
    target = event.request_kw
    reason = ""
    if not risk.complete:
        reason = "情景不全，无法核定四景共用承诺"
    elif not first.audit.passed and not first.error:
        reason = first.audit.detail
    elif risk.veto:
        if not event.can_reduce:
            reason = "必须足额响应，风控驳回"
        else:
            units = floor((risk.common.limit_kw + 1e-9) / event.step_kw)
            target = round(units * event.step_kw, 12)
            if target < event.step_kw - 1e-9 or target >= event.request_kw:
                reason = "无满足步长与全部约束的替代量"
    elif first.error:
        reason = first.error

    selected = None
    if not reason:
        request = publish("总管", parents, first.audit.detail,
                          f"按 {target:g} kW 重算共用计划，限一次", "rounds[1].kw",
                          {"复核重算目标": ("重算 kW", target),
                           "跟踪减量幅度": ("减量 kW", event.request_kw - target)})
        final, parents = attempt(target, True, (request, f, g))
        if final.review.veto or not final.audit.passed or not final.review.common.feasible:
            reason = final.review.veto or final.audit.detail
        else:
            selected = final.kw
            reason = "四景共用计划逐段通过，待人工决定"
    elif previous and previous not in reason:
        reason += "。" + previous
    publish("总管", parents, rounds[-1].audit.detail,
            (f"建议 {selected:g} kW · " if selected else "不参与 · ") + reason,
            "recommended_kw", {"人工复核建议" if selected else "复盘不参与原因":
                                   ("建议 kW" if selected else "原邀约 kW", selected or event.request_kw),
                               "核查复核覆盖": ("复核通过景数", len(rounds[-1].audit.metrics))}, len(rounds))
    return Report(revision=revision, digest=digest, plan_id=plan_id, inputs=inputs,
                  forecast=prediction, grid=terms, rounds=rounds, proposals=messages,
                  recommended_kw=selected, reason=reason,
                  residual_risk="仅覆盖给定样本。未验证真实预测精度、当地结算、调频跟踪或实站控制。")
