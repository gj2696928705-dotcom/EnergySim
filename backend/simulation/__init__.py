"""Immutable inputs and physical time base for one AC-side station."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, model_validator

N = 96
DT = 0.25
EPS = 1e-6
SLOTS = range(N)
EXAMPLE = Path(__file__).resolve().parents[2] / "examples" / "sunny.json"

def require_day(value):
    # Count the submitted values before element validation. An invalid value is
    # still a slot, so it must not cause a spurious second length violation.
    if not isinstance(value, (tuple, list)):
        raise ValueError("需要 96 点数组")
    if len(value) != N:
        raise ValueError(f"需要 {N} 点，实际 {len(value)} 点")
    return value


Power = Annotated[float, Field(ge=0, le=1_000_000, strict=True)]
Series = Annotated[tuple[Power, ...], BeforeValidator(require_day),
                   Field(json_schema_extra={"minItems": N, "maxItems": N})]
Ratio = Annotated[float, Field(ge=0, le=1, strict=True)]
Efficiency = Annotated[float, Field(gt=0, le=1, strict=True)]
Label = Annotated[str, Field(min_length=1, max_length=48, pattern=r"^[\p{L}\p{N}][\p{L}\p{N}_. -]*$")]


def clock(slot: int) -> str:
    return f"{slot // 4:02}:{slot % 4 * 15:02}"


class Frozen(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)


class Battery(Frozen):
    capacity_kwh: Power
    min_soc: Ratio
    max_soc: Ratio
    initial_soc: Ratio
    final_soc: Ratio
    charge_kw: Power
    discharge_kw: Power
    eta_charge: Efficiency
    eta_discharge: Efficiency

    @model_validator(mode="after")
    def check_soc(self) -> Self:
        if not all(self.min_soc <= x <= self.max_soc for x in (self.initial_soc, self.final_soc)):
            raise ValueError("日初、日末 SOC 必须在 SOC 上下限之间")
        return self

    def kwh(self, soc: float) -> float:
        return self.capacity_kwh * soc


class Order(Frozen):
    id: Label
    port: Label
    arrival: int = Field(ge=0, lt=N, strict=True)
    departure: int = Field(gt=0, le=N, strict=True)
    demand_kwh: Power
    vehicle_kw: Power
    port_kw: Power

    @model_validator(mode="after")
    def check_window(self) -> Self:
        if self.arrival >= self.departure:
            raise ValueError(f"{self.id} 离站必须晚于到站")
        return self

    def limit(self, slot: int) -> float:
        if self.arrival <= slot < self.departure:
            return min(self.vehicle_kw, self.port_kw)
        return 0.0


class Scenario(Frozen):
    version: Literal[1]
    name: Label
    base_kw: Series
    pv_kw: Series
    price: Series
    grid_limit_kw: Series
    battery: Battery
    orders: tuple[Order, ...] = Field(max_length=64)

    @model_validator(mode="after")
    def check_ids(self) -> Self:
        if len({o.id for o in self.orders}) != len(self.orders):
            raise ValueError("订单编号不能重复")
        for i, order in enumerate(self.orders):
            for other in self.orders[:i]:
                if (order.port == other.port and order.arrival < other.departure
                        and other.arrival < order.departure):
                    raise ValueError(f"端口 {order.port} 占用冲突：{other.id} 与 {order.id}")
        return self

    def fingerprint(self) -> str:
        raw = json.dumps(self.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(raw.encode()).hexdigest()


def read_scenario(path: Path = EXAMPLE) -> Scenario:
    return Scenario.model_validate_json(path.read_bytes())


class Plan(Frozen):
    vehicles_kw: dict[str, Series]
    grid_kw: Series
    charge_kw: Series
    discharge_kw: Series
    curtailed_kw: Series
    energy_kwh: tuple[Power, ...] = Field(min_length=N + 1, max_length=N + 1)
