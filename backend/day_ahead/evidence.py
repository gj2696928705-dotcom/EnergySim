"""Allowlisted actions and the numeric report fields that support them."""

from .models import CASES, Forecast, GridTerms, Inputs, Review

Options = dict[str, tuple[str, float]]


def forecast_options(inputs: Inputs, forecast: Forecast) -> Options:
    return {"核对压力样本覆盖": ("样本数", len(forecast.samples)),
            "复查低出力假设": ("偏低峰值 kW", max(inputs.low_pv_kw)),
            "复查临时到站假设": ("增单 kWh", inputs.extra.demand_kwh)}


def grid_options(terms: GridTerms) -> Options:
    return {"核对基线": ("基线 kW", terms.invitation.baseline_kw),
            "排查重复承诺": ("上调预留 kWh", terms.reserved_kwh),
            "核对邀约规模": ("邀约 kW", terms.invitation.request_kw)}


def dispatch_options(kw: float, plan_count: int) -> Options:
    return {"复核计划覆盖": ("已生成计划数", plan_count),
            "检查逐段放电目标": ("拟削减 kW", kw)}


def risk_options(review: Review) -> Options:
    return {"追查能量缺口" if review.veto else "核对剩余裕度":
                ("可用减需求 kWh", review.common.available_kwh - review.common.required_kwh),
            "排查功率瓶颈": ("功率上限 kW", review.common.power_limit_kw),
            "复查缺失情景": ("缺景数", len(CASES) - len(review.cases))}


def replan_options(request_kw: float, target_kw: float) -> Options:
    return {"复核重算目标": ("重算 kW", target_kw),
            "跟踪减量幅度": ("减量 kW", request_kw - target_kw)}


def final_options(request_kw: float, suggested_kw: float | None, replay_count: int) -> Options:
    return {"人工复核建议" if suggested_kw else "复盘不参与原因":
                ("最大 kW" if suggested_kw else "原邀约 kW", suggested_kw or request_kw),
            "核查复核覆盖": ("复核通过景数", replay_count)}
