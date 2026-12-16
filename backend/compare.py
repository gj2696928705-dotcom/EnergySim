"""Run on a single frozen input and publish only independently verified plans."""
from __future__ import annotations

import ortools
from pydantic import ValidationError

from backend import __version__
from backend.simulation import Frozen, Plan, Scenario
from backend.strategies import Unavailable, baseline, immediate, optimize
from backend.validation import Metrics, Violation, verify

SCOPE = ("仅余光充储，禁止电网充储和反送。B 固定随到随充，C 联合调度。"
         "最优指各自约束下全天购电费最低。")


class Result(Frozen):
    status: str
    message: str
    plan: Plan | None = None
    metrics: Metrics | None = None
    savings: float | None = None
    savings_rate: float | None = None


class Comparison(Frozen):
    version: str
    solver: str
    scope: str = SCOPE
    fingerprint: str
    scenario: Scenario
    results: dict[str, Result]


def compare(s: Scenario) -> Comparison:
    results = {}
    messages = {"rule": "规则计划", "optimal": "已证明最优", "feasible": "可行，尚未证明最优"}
    reference = None
    for name in "ABC":
        try:
            fixed = immediate(s)
            if name == "A":
                status, plan = "rule", baseline(s, fixed)
            else:
                status, plan = optimize(s, fixed if name == "B" else None)
            metrics = verify(s, plan, name)
            if name == "A":
                reference = metrics.cost
            diff = reference - metrics.cost if reference is not None else None
            results[name] = Result(status=status, message=messages[status], plan=plan,
                                   metrics=metrics, savings=diff,
                                   savings_rate=diff / reference if reference else None)
        except Unavailable as exc:
            results[name] = Result(status=exc.status, message=str(exc))
        except (Violation, ValidationError) as exc:
            results[name] = Result(status="invalid", message=f"复核失败：{exc}")
    return Comparison(version=__version__, solver=f"OR-Tools {ortools.__version__} / SCIP",
                      fingerprint=s.fingerprint(), scenario=s, results=results)
