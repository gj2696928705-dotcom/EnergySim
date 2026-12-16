"""Audit an exported comparison without importing the optimizer or running a solver."""
from __future__ import annotations

import argparse
import json
from math import isclose
from pathlib import Path

from backend.simulation import EPS, EXAMPLE, Plan, Scenario, read_scenario
from backend.validation import Metrics, verify


def check_amount(label: str, expected: float | None, actual: object) -> None:
    # A kW tolerance is too loose for a small bill or a ratio. Require relative
    # agreement, with an absolute cap for large totals. Zero must match exactly.
    if expected is None:
        if actual is not None:
            raise ValueError(f"{label} 应为 null，报告 {actual}")
    elif (type(actual) not in (float, int)
          or not isclose(expected, actual, rel_tol=1e-12, abs_tol=0.0)
          or abs(expected - actual) > EPS):
        raise ValueError(f"{label} 复算 {expected}，报告 {actual}")


def check_metrics(recomputed: Metrics, recorded: Metrics) -> None:
    def check(label, expected, actual):
        if isinstance(expected, (list, tuple)):
            if len(expected) != len(actual):
                raise ValueError(f"{label} 长度不符")
            for i, (left, right) in enumerate(zip(expected, actual)):
                check(f"{label}[{i}]", left, right)
        elif isinstance(expected, dict):
            if expected.keys() != actual.keys():
                raise ValueError(f"{label} 字段不一致")
            for key, value in expected.items():
                check(f"{label}.{key}", value, actual[key])
        elif label == "metrics.cost" or label.startswith("metrics.cumulative_cost["):
            check_amount(label, expected, actual)
        elif expected is None or actual is None:
            if expected != actual:
                raise ValueError(f"{label} 是否适用不一致")
        elif not isclose(expected, actual, rel_tol=0, abs_tol=EPS):
            raise ValueError(f"{label} 复算 {expected}，报告 {actual}")

    check("metrics", recomputed.model_dump(), recorded.model_dump())


def audit_results(s: Scenario, results: dict, *, allow_partial: bool = False) -> None:
    reference = None
    missing = []
    for key in "ABC":
        result = results[key]
        status = result["status"]
        valid_states = {"rule"} if key == "A" else {"optimal", "feasible"}
        if result["plan"] is None:
            if status not in {"infeasible", "timeout", "error", "invalid"} or result["metrics"] is not None:
                raise ValueError(f"{key} 缺少计划，状态或指标不一致")
            missing.append(key)
            current = None
        else:
            if status not in valid_states:
                raise ValueError(f"{key} 计划与状态 {status} 不一致")
            plan = Plan.model_validate(result["plan"])
            actual = verify(s, plan, key)
            check_metrics(actual, Metrics.model_validate(result["metrics"]))
            current = actual.cost
            if key == "A":
                reference = current

        # Never use a reported cost, difference or rate as a comparison input.
        difference = reference - current if reference is not None and current is not None else None
        rate = difference / reference if reference and difference is not None else None
        check_amount(f"{key}.savings", difference, result["savings"])
        check_amount(f"{key}.savings_rate", rate, result["savings_rate"])
        if current is not None:
            amount = f"{current:.12g}" if 0 < current < 0.005 else f"{current:.2f}"
            print(f"{key} 记录状态 {status}  独立复核通过  "
                  f"功率 {len(plan.grid_kw)} 段  储能 {len(plan.energy_kwh)} 个边界  "
                  f"日末 {plan.energy_kwh[-1]:g} kWh  电费 {amount} 元  "
                  f"购电 {actual.purchased_kwh:g} kWh  逐车交付 {actual.delivered_kwh} kWh")
    if missing:
        if not allow_partial or len(missing) == 3:
            raise ValueError(f"{','.join(missing)} 缺少可复算的计划")
        print(f"部分复核：{','.join(missing)} 无计划，仅检查其指标及节费字段为空，未验证不可行性")


def main() -> int:
    parser = argparse.ArgumentParser(description="由原始场景与逐段功率独立复算，不调用优化器")
    parser.add_argument("result", type=Path, help="完整结果 JSON")
    parser.add_argument("--input", type=Path, default=EXAMPLE, help="原始场景，默认使用 sunny.json")
    parser.add_argument("--allow-partial", action="store_true", help="允许部分策略无计划，仍复核所有节费字段")
    args = parser.parse_args()
    try:
        s = read_scenario(args.input)
        run = json.loads(args.result.read_bytes())
        if run["fingerprint"] != s.fingerprint() or run["scenario"] != s.model_dump(mode="json"):
            raise ValueError("场景快照或指纹与原始输入不一致")
        print(f"原始场景 {s.name}  SHA256 {s.fingerprint()}")
        audit_results(s, run["results"], allow_partial=args.allow_partial)
    except (KeyError, OSError, OverflowError, TypeError, ValueError) as exc:
        print(f"复核拒绝：{exc}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
