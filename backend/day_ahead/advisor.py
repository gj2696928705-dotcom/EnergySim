"""Optional chat-completions adapter. Only allowlisted actions and numeric evidence cross the boundary."""
from __future__ import annotations

import http.client
import json
import os
from dataclasses import dataclass, field
from time import monotonic
from urllib.parse import urlsplit

from .models import Opinion

# Each proposed action must cite the corresponding aggregate. No model text is stored.
Options = dict[str, tuple[str, float]]


@dataclass(frozen=True)
class Config:
    url: str = field(repr=False)
    model: str = field(repr=False)
    key: str = field(repr=False)
    timeout: float = 5.


def configured() -> Config | None:
    if os.getenv("ENERGYSIM_MODEL_ENABLED") != "1":
        return None
    url, model, key = (os.getenv("ENERGYSIM_MODEL_" + x, "").strip() for x in ("URL", "NAME", "KEY"))
    try:
        parts = urlsplit(url)
        timeout = float(os.getenv("ENERGYSIM_MODEL_TIMEOUT", "5"))
        if not (parts.hostname and model and key and .05 <= timeout <= 30):
            return None
        if parts.username or parts.password or parts.query or parts.fragment or parts.port == 0:
            return None
        if parts.scheme != "https" and not (
                parts.scheme == "http" and parts.hostname in ("127.0.0.1", "::1")):
            return None
    except ValueError:
        return None
    return Config(url, model, key, timeout)


def chat(config: Config, summary: dict, timeout: float) -> dict:
    parts = urlsplit(config.url)
    client = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
    connection = client(parts.hostname, parts.port, timeout=timeout)
    prompt = ("你在评议合成的园区日前仿真。根据角色、上游关注点和本轮数字，从 options 选一项最重要的复核行动。"
              "仅返回 JSON 对象，action 为选项原文，evidence 为该项对应的证据名，priority 为重点或常规。"
              "不能修改数字、否决结论或下达指令。")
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
        return json.loads(content)
    finally:
        connection.close()


class Advisor:
    """Per-run circuit breaker. Advice never becomes dispatch or confirmation authority."""

    def __init__(self, requested: bool):
        self.config = configured() if requested else None
        self.failure = "服务端未启用或配置无效" if requested and not self.config else ""
        self.deadline = monotonic() + 30

    def propose(self, role: str, version: int, options: Options, upstream: list[str]) -> Opinion:
        if self.config and not self.failure:
            summary = {"role": role, "round": version, "upstream": upstream,
                       "options": {action: {"evidence": name, "value": round(value, 6)}
                                   for action, (name, value) in options.items()}}
            try:
                remaining = self.deadline - monotonic()
                if remaining <= 0:
                    raise TimeoutError
                data = chat(self.config, summary, min(self.config.timeout, remaining))
                if (not isinstance(data, dict) or set(data) != {"action", "evidence", "priority"}
                        or data["action"] not in options or data["priority"] not in ("重点", "常规")
                        or data["evidence"] != options[data["action"]][0]):
                    self.failure = "提案越权或证据不匹配"
                else:
                    return Opinion(source="模型 API", value=options[data["action"]][1], **data)
            except TimeoutError:
                self.failure = "模型超时"
            except (OSError, http.client.HTTPException, ValueError, KeyError, IndexError, TypeError,
                    RecursionError, OverflowError):
                # Raw errors and provider bodies can contain credentials or private information.
                self.failure = "接口不可用或返回无效"
        action = next(iter(options))
        evidence, value = options[action]
        return Opinion(source="降级为规则" if self.failure else "本地规则", action=action,
                       evidence=evidence, value=value, priority="常规", fallback=self.failure)
