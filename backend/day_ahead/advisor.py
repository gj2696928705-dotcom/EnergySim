"""Optional chat-completions adapter. Only allowlisted actions and numeric evidence cross the boundary."""
from __future__ import annotations

import http.client
import json
import os
from dataclasses import dataclass, field
from time import monotonic
from urllib.parse import urlsplit

from .models import Offer, Opinion

# Each proposed action must cite the corresponding aggregate. No model text is stored.
Options = dict[str, tuple[str, float]]


@dataclass(frozen=True)
class Config:
    url: str = field(repr=False)
    model: str = field(repr=False)
    key: str = field(repr=False)
    timeout: float = 5.
    budget: float = 60.


def configured() -> Config | None:
    if os.getenv("ENERGYSIM_MODEL_ENABLED") != "1":
        return None
    url, model, key = (os.getenv("ENERGYSIM_MODEL_" + x, "").strip() for x in ("URL", "NAME", "KEY"))
    try:
        parts = urlsplit(url)
        timeout = float(os.getenv("ENERGYSIM_MODEL_TIMEOUT", "5"))
        budget = float(os.getenv("ENERGYSIM_MODEL_BUDGET", "60"))
        if not .05 <= budget <= 300:
            return None
        if not (parts.hostname and model and key and .05 <= timeout <= 30):
            return None
        if parts.username or parts.password or parts.query or parts.fragment or parts.port == 0:
            return None
        if parts.scheme != "https" and not (
                parts.scheme == "http" and parts.hostname in ("127.0.0.1", "::1")):
            return None
    except ValueError:
        return None
    return Config(url, model, key, timeout, budget)


def chat(config: Config, summary: dict, timeout: float) -> dict:
    parts = urlsplit(config.url)
    client = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
    connection = client(parts.hostname, parts.port, timeout=timeout)
    prompt = ("你在评议合成的园区日前仿真。根据角色、上游关注点和本轮数字，从 options 选一项最重要的复核行动。"
              "仅返回 JSON 对象，action 为选项原文，evidence 为该项对应的证据名，priority 为重点或常规。"
              "不能修改数字、否决结论或下达指令。")
    if "feedback" in summary:
        prompt = ("你是日前调度。根据上游证据和风控拒绝原邀约的反馈，主动提出一档更稳健的备选。"
                  "从 maximum_kw 往下减少整数个 step_kw，步数在 1 到 max_reduce_steps 之间。"
                  '仅返回 JSON 对象，格式为 {"reduce_steps":整数,"reason":"增加交付余量"}，'
                  "reason 限增加交付余量、兼顾响应量、保留更多电量。不得改变邀约、裁决或下达指令。")
    payload = {"model": config.model, "messages": [
        {"role": "system", "content": prompt},
        {"role": "user", "content": json.dumps(summary, ensure_ascii=False)}],
        "response_format": {"type": "json_object"}, "stream": False}
    try:
        connection.request("POST", parts.path or "/", json.dumps(payload).encode(),
                           {"Content-Type": "application/json", "Authorization": "Bearer " + config.key})
        response = connection.getresponse()
        if response.status != 200:
            raise ValueError("status")
        raw = response.read(65537)
        if len(raw) > 65536:
            raise ValueError("size")
        content = json.loads(raw)["choices"][0]["message"]["content"]
        if not isinstance(content, str):
            raise ValueError("content")
        return json.loads(content, object_pairs_hook=_unique)
    finally:
        connection.close()


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate fields")
    return obj


class Advisor:
    """Per-run circuit breaker. Advice never becomes dispatch or confirmation authority."""

    def __init__(self, requested: bool):
        self.config = configured() if requested else None
        self.failure = "服务端未启用或配置无效" if requested and not self.config else ""
        self.deadline = monotonic() + (self.config.budget if self.config else 0)

    def request(self, summary, validate):
        if self.config and not self.failure:
            try:
                remaining = self.deadline - monotonic()
                if remaining <= 0:
                    self.failure = "模型总时间预算已耗尽"
                    return None
                data = chat(self.config, summary, min(self.config.timeout, remaining))
                if monotonic() >= self.deadline:
                    self.failure = "模型总时间预算已耗尽"
                    return None
                try:
                    return validate(data)
                except (ValueError, TypeError, KeyError):
                    self.failure = "提案越权、参数无效或证据不匹配"
            except TimeoutError:
                self.failure = "模型超时"
            except (OSError, http.client.HTTPException, ValueError, KeyError, IndexError, TypeError,
                    RecursionError, OverflowError):
                self.failure = "接口不可用或返回无效"

    def propose(self, role: str, version: int, options: Options, upstream: list[str]) -> Opinion:
        def validate(data):
            if (not isinstance(data, dict) or set(data) != {"action", "evidence", "priority"}
                    or data["action"] not in options or data["priority"] not in ("重点", "常规")
                    or data["evidence"] != options[data["action"]][0]):
                raise ValueError
            return Opinion(source="模型 API", value=options[data["action"]][1], **data)

        summary = {"role": role, "round": version, "upstream": upstream,
                   "options": {action: {"evidence": name, "value": round(value, 6)}
                               for action, (name, value) in options.items()}}
        opinion = self.request(summary, validate)
        if opinion:
            return opinion
        action = next(iter(options))
        evidence, value = options[action]
        return Opinion(source="降级为规则" if self.failure else "本地规则", action=action,
                       evidence=evidence, value=value, priority="常规", fallback=self.failure)

    def alternative(self, version: int, feedback: dict, upstream: list[dict]) -> Opinion:
        def validate(data):
            offer = Offer.model_validate(data)
            if offer.reduce_steps > feedback["max_reduce_steps"]:
                self.failure = f"提案越权，减量仅允许 1 至 {feedback['max_reduce_steps']} 步"
                return None
            return offer

        offer = self.request({"role": "调度", "round": version, "upstream": upstream,
                              "feedback": feedback}, validate)
        source = "模型 API" if offer else "降级为规则" if self.failure else "本地规则"
        offer = offer or Offer(reduce_steps=1, reason="增加交付余量")
        return Opinion(source=source, action=offer.reason, evidence="从最大档减量步数",
                       value=offer.reduce_steps, priority="重点", fallback=self.failure, offer=offer)
