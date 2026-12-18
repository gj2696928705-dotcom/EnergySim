"""Exercise the actual HTTP adapter against a loopback-only provider."""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from backend.day_ahead import api
from backend.day_ahead.advisor import configured
from backend.day_ahead.audit import audit_report
from backend.day_ahead.models import example


@pytest.fixture
def provider(monkeypatch):
    received = []
    mode = {"response": "valid"}

    class Mock(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            assert self.path == "/v1/chat/completions"
            assert self.headers["Authorization"] == "Bearer local-test-sentinel"
            assert body["model"] == "test-provider"
            received.append(body)
            summary = json.loads(body["messages"][1]["content"])
            action = list(summary["options"])[-1]
            opinion = {"action": action, "priority": "重点", "evidence": summary["options"][action]["evidence"]}
            if mode["response"] == "timeout":
                time.sleep(.3)
                return
            if mode["response"] == "overreach":
                opinion.update(recommended_kw=8, confirm=True)
            if mode["response"] == "wrong_evidence":
                opinion.update(evidence="无依据")
            content = json.dumps(opinion) if mode["response"] != "bad" else "local-test-sentinel"
            response = json.dumps({"choices": [{"message": {"content": content}}]}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(response)))
            self.end_headers()
            self.wfile.write(response)

    with ThreadingHTTPServer(("127.0.0.1", 0), Mock) as server:
        monkeypatch.setenv("ENERGYSIM_MODEL_ENABLED", "1")
        monkeypatch.setenv("ENERGYSIM_MODEL_KEY", "local-test-sentinel")
        monkeypatch.setenv("ENERGYSIM_MODEL_NAME", "test-provider")
        monkeypatch.setenv("ENERGYSIM_MODEL_URL", f"http://127.0.0.1:{server.server_port}/v1/chat/completions")
        monkeypatch.setenv("ENERGYSIM_MODEL_TIMEOUT", "2")
        thread = threading.Thread(target=server.serve_forever, args=(.02,), daemon=True)
        thread.start()
        try:
            yield received, mode
        finally:
            server.shutdown()
            thread.join()


def solve(enabled=True, mandatory=False):
    inputs = example()
    inputs = inputs.model_copy(update={"model_requested": enabled,
                                       "invitation": inputs.invitation.model_copy(update={"can_reduce": not mandatory})})
    return api.run(api.RunRequest(**api.create().model_dump(), inputs=inputs))


def test_five_roles_with_http_and_opt_in(provider, caplog):
    received, _ = provider
    offline = solve(False)
    assert not received and all(x.opinion.source == "本地规则" for x in offline.proposals)
    report = solve()
    assert report.rounds == offline.rounds and report.recommended_kw == 4
    assert audit_report(report).passed
    assert len(received) == len(report.proposals) == 8
    assert all(x.opinion.source == "模型 API" and x.opinion.priority == "重点" for x in report.proposals)
    summaries = [json.loads(req["messages"][1]["content"]) for req in received]
    assert {x["role"] for x in summaries} == {"预测", "电网", "调度", "风控", "总管"}
    assert summaries[2]["upstream"][0] == report.proposals[0].opinion.action
    assert all(set(s) == {"role", "round", "upstream", "options"} for s in summaries)
    for secret in ("local-test-sentinel", "test-provider", "127.0.0.1"):
        assert secret not in report.model_dump_json() + caplog.text
    for identifier in ("EV-01", "P01", report.plan_id, "pv_kw", "site", report.digest):
        assert identifier not in json.dumps(summaries)
    assert solve(mandatory=True).recommended_kw is None


@pytest.mark.parametrize("reply,reason", [
    ("timeout", "超时"), ("bad", "无效"), ("overreach", "越权"), ("wrong_evidence", "证据")])
def test_model_fault_isolated(provider, monkeypatch, reply, reason):
    received, mode = provider
    mode["response"] = reply
    if reply == "timeout":
        monkeypatch.setenv("ENERGYSIM_MODEL_TIMEOUT", ".1")
    report = solve()
    assert report.recommended_kw == 4 and audit_report(report).passed
    assert all(x.opinion.source == "降级为规则" and reason in x.opinion.fallback for x in report.proposals)
    assert len(received) == 1
    assert "local-test-sentinel" not in report.model_dump_json()


def test_server_gate_and_https(provider, monkeypatch):
    received, _ = provider
    monkeypatch.delenv("ENERGYSIM_MODEL_ENABLED")
    assert solve().proposals[0].opinion.source == "降级为规则"
    monkeypatch.setenv("ENERGYSIM_MODEL_ENABLED", "1")
    for url in ("http://example.invalid", "https://user:password@example.invalid", "https://example.invalid/?token=x"):
        monkeypatch.setenv("ENERGYSIM_MODEL_URL", url)
        assert configured() is None
    assert not received
