import json
import sqlite3

import httpx
import pytest
from pydantic import ValidationError

from phoenix import investigation as ai
from phoenix.benchmark_rca import read_evidence
from phoenix.core import database


def transport(monkeypatch, envelope):
    requests = []
    client_type = httpx.Client

    def reply(request):
        requests.append(request)
        return httpx.Response(200, json=envelope)

    monkeypatch.setattr(
        ai.httpx, "Client", lambda **kw: client_type(transport=httpx.MockTransport(reply), **kw)
    )
    return requests


def test_local_diagnosis_constrains_citations_and_uses_cpu(monkeypatch):
    result = dict(
        cause="A discount may be missing.",
        uncertainty="Original input was not saved.",
        evidence_refs=["log:1", "git:2"],
        recommended_test="Compare zero and null discounts.",
    )
    requests = transport(monkeypatch, {"done": True, "message": {"content": json.dumps(result)}})
    evidence = [{"id": "log:1"}, {"id": "git:2"}]
    assert ai.diagnose(evidence, "qwen2.5-coder:3b", 0) == result
    assert str(requests[0].url) == "http://127.0.0.1:11434/api/chat"
    body = json.loads(requests[0].content)
    assert body["format"]["properties"]["evidence_refs"]["items"]["enum"] == ["log:1", "git:2"]
    assert body["model"] == "qwen2.5-coder:3b" and body["keep_alive"] == 0
    assert body["options"]["num_gpu"] == 0


@pytest.mark.parametrize(
    "envelope,error",
    [
        ({"done": True, "message": {"content": "{}"}}, ValidationError),
        ({"done": True, "done_reason": "length", "message": {"content": "{}"}}, ValueError),
        ({"done": False, "message": {"content": "{}"}}, ValueError),
    ],
)
def test_incomplete_or_invalid_diagnosis_is_rejected(monkeypatch, envelope, error):
    transport(monkeypatch, envelope)
    with pytest.raises(error):
        ai.diagnose([{"id": "metric:1"}])


def test_repeated_log_samples_keep_one_citable_example(monkeypatch):
    evidence = [
        {"id": "log:first", "code": "DISCOUNT_TYPE_ERROR"},
        {"id": "log:second", "code": "DISCOUNT_TYPE_ERROR"},
        {"id": "git:rule", "source": "return cents - discount"},
    ]
    answer = dict(
        cause="Review the recorded subtraction.",
        uncertainty="Input unknown.",
        evidence_refs=["log:first", "git:rule"],
        recommended_test="Compare null and zero.",
    )
    calls = transport(monkeypatch, {"done": True, "message": {"content": json.dumps(answer)}})
    assert ai.diagnose(evidence) == answer
    body = json.loads(calls[0].content)
    packet = json.loads(body["messages"][1]["content"])["evidence"]
    assert packet == [dict(evidence[0], matching_logs_in_packet=2), evidence[2]]
    assert "matching_logs_in_packet" not in evidence[0]
    assert body["format"]["properties"]["evidence_refs"]["items"]["enum"] == [
        "log:first",
        "git:rule",
    ]


@pytest.mark.parametrize(
    "kind, health, requests, facts",
    [
        ("health_failure", 0, 0, "the health check failed. The payment request counter was available."),
        ("telemetry_stale", 1, None, "the health check passed. The payment request counter was unavailable."),
    ],
)
def test_probe_diagnosis_keeps_telemetry_and_logs(monkeypatch, kind, health, requests, facts):
    metric = {"id": "metric:1", "kind": kind, "health": health, "requests": requests}
    evidence = [
        {"id": "log:1", "code": "DEMO_FORCED_ERROR"},
        metric,
        {"id": "git:2", "source": "return cents - discount"},
    ]
    answer = dict(
        cause="Probe observation.", uncertainty="Cause unknown.",
        evidence_refs=["metric:1"], recommended_test="Compare /health and /metrics.",
    )
    reply = {"done": True, "message": {"content": json.dumps(answer)}}
    calls = transport(monkeypatch, reply)
    assert ai.diagnose(evidence) == answer
    body = json.loads(calls[0].content)
    prompt = json.loads(body["messages"][1]["content"])
    assert prompt["evidence"] == [dict(evidence[0], matching_logs_in_packet=1), metric]
    assert facts in prompt["task"]
    assert "/health" in prompt["task"] and "/metrics" in prompt["task"]
    assert body["format"]["properties"]["evidence_refs"]["items"]["enum"] == ["log:1", "metric:1"]
    reply["message"]["content"] = json.dumps(dict(answer, evidence_refs=["git:2"]))
    with pytest.raises(ValueError, match="unknown evidence reference"):
        ai.diagnose(evidence)


def test_benchmark_reads_saved_packet_without_initializing_state(home, tmp_path):
    from conftest import open_incident

    iid = open_incident(home)
    evidence = [{"id": "metric:1", "kind": "health_failure", "health": 0}]
    with database(home.db, True) as db:
        db.execute("UPDATE incidents SET evidence=? WHERE id=?", (json.dumps(evidence), iid))
    assert read_evidence(home.root, iid) == (home.config()["revision"], evidence)
    with pytest.raises(ValueError, match="not found"):
        read_evidence(home.root, "missing")
    empty = tmp_path / "unused-state"
    with pytest.raises(sqlite3.OperationalError):
        read_evidence(empty, iid)
    assert not empty.exists()
