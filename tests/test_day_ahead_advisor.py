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
            if "feedback" in summary:
                opinion = mode.get("offer", {"reduce_steps": 1, "reason": "兼顾响应量"})
                if mode["response"] == "slow_offer":
                    time.sleep(.3)
                    return
            else:
                action = list(summary["options"])[-1]
                opinion = {"action": action, "priority": "重点",
                           "evidence": summary["options"][action]["evidence"]}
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
        monkeypatch.setenv("ENERGYSIM_MODEL_BUDGET", "60")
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
    assert len(received) == len(report.proposals) == 10
    assert all(x.opinion.source == "模型 API" and x.opinion.priority == "重点" for x in report.proposals)
    summaries = [json.loads(req["messages"][1]["content"]) for req in received]
    assert {x["role"] for x in summaries} == {"预测", "电网", "调度", "风控", "总管"}
    assert summaries[2]["upstream"][0] == report.proposals[0].opinion.action
    assert all(set(s) == {"role", "round", "upstream", "options"} for s in summaries if "feedback" not in s)
    proposal = summaries[7]
    assert proposal["role"] == "调度" and proposal["feedback"]["vetoed"]
    assert proposal["feedback"]["maximum_kw"] == 4
    assert proposal["feedback"]["gap_kwh"] == pytest.approx(7.9)
    assert proposal["upstream"][2]["role"] == "风控"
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

def test_two_executable_offers_on_identical_inputs(provider):
    _, mode = provider
    offline = solve(False)
    for steps in (2, 3):
        mode["offer"] = {"reduce_steps": steps, "reason": "保留更多电量"}
        report = solve()
        assert report.digest == offline.digest and report.plan_id != offline.plan_id
        assert report.grid == offline.grid and report.grid.invitation.request_kw == 8
        assert report.rounds[:2] == offline.rounds[:2]
        assert report.proposals[7].opinion.offer.model_dump() == mode["offer"]
        assert report.candidates[1].source == "模型 API"
        assert report.candidates[1].reduce_steps == steps
        assert report.candidates[1].kw == 4 - steps
        for plan in report.rounds[2].plans.values():
            assert plan.grid_kw[72:80] == pytest.approx([6 + steps]*8)
        assert audit_report(report).passed


@pytest.mark.parametrize("bad", [0, -1, 4, True, 1.5, "2", None, [], {"step": 2}])
def test_bad_steps_cannot_enter_a_plan(provider, bad):
    received, mode = provider
    mode["offer"] = {"reduce_steps": bad, "reason": "兼顾响应量"}
    report = solve()
    assert len(received) == 8
    assert report.candidates[1].source == "降级为规则"
    assert report.candidates[1].kw == 3 and audit_report(report).passed


@pytest.mark.parametrize("fault", ["slow_offer", "extra", "text"])
def test_alternative_fault_does_not_get_stored(provider, monkeypatch, fault):
    _, mode = provider
    if fault == "slow_offer":
        monkeypatch.setenv("ENERGYSIM_MODEL_TIMEOUT", ".15")
        mode["response"] = fault
    elif fault == "extra":
        mode["offer"] = {"reduce_steps": 2, "reason": "兼顾响应量", "approved": True}
    else:
        mode["offer"] = {"reduce_steps": 2, "reason": "arbitrary provider text"}
    report = solve()
    assert ("超时" if fault == "slow_offer" else "越权") in report.candidates[1].fallback
    assert "arbitrary provider text" not in report.model_dump_json()
    assert report.candidates[1].kw == 3 and audit_report(report).passed

@pytest.mark.parametrize("budget,calls", [(60, 10), (28, 7)])
def test_eighth_request_uses_remaining_budget(provider, monkeypatch, budget, calls):
    received, mode = provider
    mode["offer"] = {"reduce_steps": 2, "reason": "兼顾响应量"}
    monkeypatch.setenv("ENERGYSIM_MODEL_BUDGET", str(budget))
    # Advance the run clock by four seconds after each completed HTTP request.
    monkeypatch.setattr("backend.day_ahead.advisor.monotonic", lambda: len(received) * 4)
    report = solve()
    assert len(received) == calls and audit_report(report).passed
    offer = report.candidates[1]
    assert offer.kw == (2 if calls == 10 else 3)
    assert offer.source == ("模型 API" if calls == 10 else "降级为规则")
    assert ("预算" in offer.fallback) == (calls == 7)
