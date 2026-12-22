"""One bounded event stream drives both JSON and live runs."""
from collections.abc import Iterator
from math import ceil, floor
from uuid import uuid4

from backend.simulation import EPS, clock

from . import policies
from .advisor import Advisor, Options
from .audit import check_plans
from .models import CASES, Audit, DecisionSummary, Inputs, Proposal, Report, Round, candidate


def coordinate(inputs: Inputs, revision: int) -> Report:
    return next(item for item in negotiate(inputs, revision) if isinstance(item, Report))


def negotiate(inputs: Inputs, revision: int) -> Iterator[Proposal | Report]:
    digest, plan_id = inputs.digest(), uuid4().hex
    messages: list[Proposal] = []
    rounds: list[Round] = []
    candidates = []
    previous = ""
    advisor = Advisor(inputs.model_requested)

    def publish(role, parents, basis, result, ref, options: Options, version=1, opinion=None):
        sequence = len(messages) + 1
        if opinion is None:
            upstream = [messages[i-1].opinion.action for i in parents]
            opinion = advisor.propose(role, version, options, upstream)
        messages.append(Proposal(sequence=sequence, parents=parents, revision=revision,
                                 digest=digest, plan_id=plan_id, version=version, role=role,
                                 basis=basis, result=result, output_ref=ref, previous_veto=previous,
                                 opinion=opinion))
        return messages[-1]

    prediction = policies.forecast(inputs)
    f = publish("预测", (), prediction.source,
                f"预测 {prediction.target_day} 共 {len(prediction.samples)} 景，"
                f"初始电量 {prediction.initial_kwh:g} kWh", "forecast",
                {"核对压力样本覆盖": ("样本数", len(prediction.samples)),
                 "复查低出力假设": ("偏低峰值 kW", max(inputs.low_pv_kw)),
                 "复查临时到站假设": ("增单 kWh", inputs.extra.demand_kwh)})
    yield f
    terms = policies.grid(inputs.invitation)
    event = terms.invitation
    g = publish("电网", (), terms.settlement,
                f"{clock(event.start)}–{clock(event.end)} 邀约 {event.request_kw:g} kW，"
                f"预留 {terms.reserved_kwh:g} kWh，" +
                (f"可按 {event.step_kw:g} kW 步长减量" if event.can_reduce else "必须足额"), "grid",
                {"核对基线": ("基线 kW", event.baseline_kw),
                 "排查重复承诺": ("上调预留 kWh", terms.reserved_kwh),
                 "核对邀约规模": ("邀约 kW", event.request_kw)})

    yield g

    def attempt(kw, common, parents, opinion=None):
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
                     "检查逐段放电目标": ("拟削减 kW", kw)}, version, opinion)
        yield d
        review = policies.review(prediction, terms, kw)
        audit = (Audit(passed=False, detail=error) if error else
                 check_plans(inputs, plans, kw, common=common))
        rounds.append(Round(version=version, kw=kw, scope="common" if common else "normal",
                            plans=plans, error=error, review=review, audit=audit))
        risk = publish("风控", (d.sequence, f.sequence, g.sequence), f"扣除同窗预留，核算 {len(review.cases)} 景功率与电量",
                       ("驳回 · " + review.veto if review.veto else
                        f"{kw:g} kW · {audit.detail} · 共用上限 {review.common.limit_kw:.6g} kW"),
                       ref + ".review",
                       {"追查能量缺口" if review.veto else "核对剩余裕度":
                            ("可用减需求 kWh", review.common.available_kwh - review.common.required_kwh),
                        "排查功率瓶颈": ("功率上限 kW", review.common.power_limit_kw),
                        "复查缺失情景": ("缺景数", len(CASES) - len(review.cases))}, version)
        yield risk
        if common and audit.passed and review.complete and not review.veto and review.common.feasible:
            candidates.append(candidate(rounds[-1], d, inputs.model_requested))
        return rounds[-1], (d.sequence, risk.sequence)

    first, parents = yield from attempt(event.request_kw, False, (f.sequence, g.sequence))
    risk = first.review
    previous = risk.veto
    target = event.request_kw
    units = floor((risk.common.limit_kw + 1e-9) / event.step_kw)
    reason = ""
    if not risk.complete:
        reason = "情景不全，无法核定四景共用承诺"
    elif not first.audit.passed and not first.error:
        reason = first.audit.detail
    elif risk.veto:
        if not event.can_reduce:
            reason = "必须足额响应，风控驳回"
        else:
            target = round(units * event.step_kw, 12)
            if target < event.step_kw - 1e-9 or target >= event.request_kw:
                reason = "无满足步长与全部约束的替代量"
    elif first.error:
        reason = first.error

    if not reason:
        request = publish("总管", parents, previous or first.audit.detail,
                          f"按 {target:g} kW 重算共用计划" + ("，再检查可减档位" if previous else ""),
                          "rounds[1].kw", {"复核重算目标": ("重算 kW", target),
                                            "跟踪减量幅度": ("减量 kW", event.request_kw - target)})
        yield request
        maximum, parents = yield from attempt(target, True, (request.sequence, f.sequence, g.sequence))
        if not candidates:
            reason = maximum.review.veto or maximum.audit.detail
        elif previous:
            # A smaller discharge can violate the grid cap. Exclude such steps up front.
            floor_kw = max(min(event.baseline_kw, max(s.net_kw[t] for s in prediction.samples.values()))
                           - terms.reserved_kw[t] - inputs.site.grid_limit_kw[t] for t in event.slots)
            steps = units - max(1, ceil((floor_kw - EPS) / event.step_kw))
            if steps > 0:
                sources = (f.sequence, g.sequence, request.parents[1], request.sequence, *parents)
                upstream = [dict(role=messages[i-1].role, **messages[i-1].opinion.model_dump(
                    include={"action", "evidence", "value"})) for i in sources]
                feedback = dict(vetoed=True, request_kw=event.request_kw, hours=event.hours,
                                baseline_kw=event.baseline_kw, step_kw=event.step_kw,
                                reserved_kwh=terms.reserved_kwh, limit_kw=risk.common.limit_kw,
                                available_kwh=risk.common.available_kwh, gap_kwh=risk.common.gap_kwh,
                                maximum_kw=target, max_reduce_steps=steps)
                opinion = advisor.alternative(len(rounds) + 1, feedback, upstream)
                alternative = round((units - opinion.offer.reduce_steps) * event.step_kw, 12)
                _, second = yield from attempt(alternative, True, sources, opinion)
                parents += second
                if len(candidates) != 2:
                    # A failed shared replay must never be silently promoted or hidden.
                    candidates.clear()
                    reason = rounds[-1].review.veto or rounds[-1].audit.detail
    elif previous and previous not in reason:
        reason += "。" + previous

    suggested = candidates[0].kw if candidates else None
    if candidates:
        reason = "、".join(f"{c.kw:g} kW（余量 {c.margin_kwh:g} kWh）" for c in candidates)
        reason += " 四景逐段通过"
    yield publish("总管", parents, rounds[-1].audit.detail,
                  ("可选 " if suggested else "不参与 · ") + reason,
                  "candidates", {"人工复核建议" if suggested else "复盘不参与原因":
                                     ("最大 kW" if suggested else "原邀约 kW", suggested or event.request_kw),
                                 "核查复核覆盖": ("复核通过景数", len(rounds[-1].audit.metrics))}, len(rounds))
    summary = DecisionSummary(initial_recommended_kw=suggested, selected_kw=None, confirmed_kw=None,
                              decision_status="待选择" if candidates else "无可选方案")
    yield Report(summary=summary, revision=revision, digest=digest, plan_id=plan_id, inputs=inputs,
                 forecast=prediction, grid=terms, rounds=rounds, proposals=messages,
                 candidates=candidates, recommended_kw=suggested, reason=reason,
                 residual_risk="仅覆盖给定样本。未验证真实预测精度、当地结算、调频跟踪或实站控制。")
