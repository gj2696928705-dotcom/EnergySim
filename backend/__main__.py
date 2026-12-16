"""Usage: python -m backend [examples/sunny.json] [--json result.json]."""
import argparse
from pathlib import Path

from pydantic import ValidationError

from backend.compare import compare
from backend.simulation import EXAMPLE, read_scenario


def main():
    parser = argparse.ArgumentParser(description="EnergySim 单日离线仿真")
    parser.add_argument("scenario", type=Path, default=EXAMPLE, nargs="?")
    parser.add_argument("--json", type=Path, help="另存完整复核结果（新文件）")
    args = parser.parse_args()
    try:
        data = compare(read_scenario(args.scenario))
        if args.json:
            with args.json.open("x", encoding="utf-8") as out:
                out.write(data.model_dump_json(indent=2))
    except (OSError, ValidationError) as exc:
        parser.error(str(exc))
    print(f"{data.scenario.name}  SHA256 {data.fingerprint}")
    for key, result in data.results.items():
        m = result.metrics
        if not m:
            print(key, result.status, result.message)
            continue
        pv = f"{m.utilization:.2%}" if m.utilization is not None else "不适用"
        amount = f"{m.cost:.12g}" if 0 < m.cost < 0.005 else f"{m.cost:.2f}"
        print(f"{key} {result.status}  {amount} 元  {m.purchased_kwh:.2f} kWh  "
              f"峰值 {m.peak_kw:.2f} kW  消纳 {pv}  完成 {m.completed}/{len(data.scenario.orders)}"
              f"  日末 {result.plan.energy_kwh[-1]:.2f} kWh")
    return int(any(r.metrics is None for r in data.results.values()))


if __name__ == "__main__":
    raise SystemExit(main())
