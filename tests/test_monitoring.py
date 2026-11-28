import json
import time

import pytest
from conftest import open_incident

from phoenix import investigation as ai
from phoenix.core import SEEDED, STABLE, database, stamp
from phoenix.engine import fault_condition


def samples(errors=1, count=3):
    return [
        dict(
            at=t,
            health=1,
            requests=count * t,
            errors=errors * t,
            seconds=0,
            revision="r",
            instance="i",
        )
        for t in range(0, 125, 5)
    ]


def test_rule_needs_mature_windows_traffic_and_fresh_metrics():
    assert fault_condition(samples(), 120) == ("payment_errors", 120)
    assert fault_condition(samples()[:-1], 115) == (None, None)
    assert fault_condition(samples(0), 120) == (None, None)
    assert fault_condition(samples(0, 0.1), 120) == (None, None)
    changed = samples()
    changed[10]["requests"] = None
    assert fault_condition(changed, 120) == (None, None)
    assert fault_condition([], 120)[0] == "telemetry_stale"


def test_health_dedup_and_unknown_in_dashboard(rig, monkeypatch):
    from conftest import login

    home, target, engine, client = rig
    now = time.time()
    for i in range(6):
        monkeypatch.setattr(time, "time", lambda: now + 5 * i)
        target.healthy = i < 2
        engine.tick()
    with database(home.db) as db:
        assert (
            db.execute("SELECT count(*) FROM incidents WHERE kind='health_failure'").fetchone()[0]
            == 1
        )
    login(home, client, "viewer")
    target.metrics = False
    monkeypatch.setattr(time, "time", lambda: now + 40)
    engine.tick()
    assert client.get("/api/apps/demo-payment/health").json()["status"] == "UNKNOWN"


def test_evidence_uses_allowed_fields_only(home):
    now = time.time()
    revision = home.config()["revision"]
    row = dict(
        at=stamp(now),
        revision=revision,
        service="demo-payment",
        request_id="a" * 24,
        status=500,
        code="DISCOUNT_TYPE_ERROR",
        authorization="SYNTHETIC_TEST_TOKEN",
    )
    home.logs.write_text(json.dumps(row), encoding="utf-8")
    evidence = ai.collect(home, "payment_errors", (now, 1, 20, 9, 1, revision, "i"))
    assert "SYNTHETIC_TEST_TOKEN" not in json.dumps(evidence)
    assert len(evidence) == 3 and evidence[-1]["source"] == SEEDED


def test_local_model_outage_is_recorded_monitoring_continues(rig, monkeypatch):
    home, target, engine, _ = rig
    iid = open_incident(home)

    def offline(*args):
        raise ai.ModelUnavailable("offline")

    monkeypatch.setattr(ai, "diagnose", offline)
    monkeypatch.setattr(engine, "background", lambda f, *a: f(*a))
    engine.investigate(iid)
    engine.tick()
    with database(home.db) as db:
        assert db.execute("SELECT state FROM incidents WHERE id=?", (iid,)).fetchone()[0] == "OPEN"
        assert db.execute("SELECT count(*) FROM samples").fetchone()[0] == 1
        assert (
            db.execute("SELECT count(*) FROM audit WHERE event='diagnose_incomplete'").fetchone()[0]
            == 1
        )


def test_unlinked_diagnosis_and_external_patch_rejected(monkeypatch):
    bad = ai.Diagnosis(
        cause="Example",
        uncertainty="Unverified",
        evidence_refs=["log:missing"],
        recommended_test="Check",
    )
    monkeypatch.setattr(ai, "ask", lambda *args: bad)
    with pytest.raises(ValueError):
        ai.diagnose([{"id": "metric:1"}])
    monkeypatch.setattr(ai, "ask", lambda *args: ai.Candidate(path="elsewhere", replacement=STABLE))
    with pytest.raises(ValueError):
        ai.propose([])


def test_worktree_and_verification_fail_closed(home, monkeypatch):
    base = home.config()["revision"]
    with home.checkout(base) as work:
        assert (work / "payment_rule.py").read_text() == SEEDED
    assert not work.exists()
    monkeypatch.setattr(ai.shutil, "which", lambda _: None)
    with pytest.raises(RuntimeError, match="Docker unavailable"):
        ai.verify(home, base, STABLE)
    assert home.config()["revision"] == base
