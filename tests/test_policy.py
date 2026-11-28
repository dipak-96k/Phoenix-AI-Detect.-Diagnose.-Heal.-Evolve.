import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from conftest import action, login, open_incident, post

from phoenix.core import database
from phoenix.engine import Refused


def test_dashboard_decision_exactly_once(rig):
    home, target, engine, client = rig
    iid = open_incident(home)
    csrf = login(home, client, "operator")
    assert post(client, f"/incidents/{iid}/propose", csrf, operation="restart").status_code == 303
    with database(home.db) as db:
        aid, fp = db.execute("SELECT id,fingerprint FROM actions").fetchone()
    url = f"/actions/{aid}/approve"
    assert target.restarts == 0
    assert post(client, url, csrf, fingerprint=fp).status_code == 403
    csrf = login(home, client, "approver")
    assert "Approve and execute" in client.get("/incidents/" + iid).text
    assert post(client, url, "wrong", fingerprint=fp).status_code == 403
    assert (
        client.post(
            url,
            data={"csrf": csrf, "fingerprint": fp},
            headers={"Origin": "http://elsewhere.invalid"},
        ).status_code
        == 403
    )
    assert post(client, url, csrf, fingerprint="changed").status_code == 409
    assert target.restarts == 0
    assert post(client, url, csrf, fingerprint=fp).status_code == 303
    assert post(client, url, csrf, fingerprint=fp).status_code == 409
    assert target.restarts == 1
    with database(home.db) as db:
        events = [
            r[0] for r in db.execute("SELECT event FROM audit WHERE action=? ORDER BY seq", (aid,))
        ]
        assert (
            events.count("execution_started") == 1
            and "approved" in events
            and "request_denied" in events
        )
        assert db.execute("SELECT state FROM incidents").fetchone()[0] == "VERIFYING_HEALTH"
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("DELETE FROM audit")


@pytest.mark.parametrize("failure", ["reject", "expired", "target", "binding", "identity"])
def test_policy_refuses_unsafe_decisions(rig, failure):
    home, target, engine, client = rig
    iid = open_incident(home)
    aid = engine.propose_action(iid, "restart")
    fp = action(home, aid)["fingerprint"]
    csrf = login(home, client, "approver")
    if failure == "reject":
        assert post(client, f"/actions/{aid}/reject", csrf, fingerprint=fp).status_code == 303
    elif failure == "identity":
        target.identity = False
    else:
        with database(home.db, True) as db:
            if failure == "expired":
                db.execute("UPDATE actions SET expires=0 WHERE id=?", (aid,))
            elif failure == "binding":
                db.execute("UPDATE actions SET operation='rollback' WHERE id=?", (aid,))
            else:
                db.execute("UPDATE actions SET target='other' WHERE id=?", (aid,))
    assert post(client, f"/actions/{aid}/approve", csrf, fingerprint=fp).status_code == 409
    assert target.restarts == 0
    if failure == "expired":
        assert action(home, aid)["status"] == "EXPIRED"


def test_parallel_approval_has_one_winner(rig):
    home, target, engine, _ = rig
    aid = engine.propose_action(open_incident(home), "restart")
    fp = action(home, aid)["fingerprint"]

    def click(_):
        try:
            engine.decide(aid, fp, True)
            return 1
        except Refused:
            return 0

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sum(pool.map(click, range(2))) == 1
    assert target.restarts == 1


def test_only_approved_bounded_changes(rig):
    home, _, engine, _ = rig
    iid = open_incident(home)
    original = home.config()
    for op, value in [("apply_patch", None), ("set_limit", 0), ("arbitrary", None)]:
        with pytest.raises(Refused):
            engine.propose_action(iid, op, value)
    aid = engine.propose_action(iid, "set_limit", 2500)
    assert home.config() == original
    engine.decide(aid, action(home, aid)["fingerprint"], True)
    assert home.config()["limit_cents"] == 2500


def test_rejected_rollback_leaves_active_code_intact(rig):
    home, _, engine, _ = rig
    iid = open_incident(home)
    base = home.config()
    aid = engine.propose_action(iid, "rollback")
    engine.decide(aid, action(home, aid)["fingerprint"], False)
    assert home.config() == base
    aid = engine.propose_action(iid, "rollback")
    engine.decide(aid, action(home, aid)["fingerprint"], True)
    assert home.config()["revision"] == home.git("rev-parse", "refs/heads/stable")


@pytest.mark.parametrize("healthy,expected", [(True, "SUCCEEDED"), (False, "ESCALATED")])
def test_sustained_recovery_or_escalation(rig, monkeypatch, healthy, expected):
    home, target, engine, _ = rig
    iid = open_incident(home)
    aid = engine.propose_action(iid, "restart")
    engine.decide(aid, action(home, aid)["fingerprint"], True)
    now = action(home, aid)["completed"]
    target.healthy = healthy
    for i in range(1, 14):
        monkeypatch.setattr(time, "time", lambda: now + 5 * i)
        engine.tick()
        if i == 1:
            assert action(home, aid)["status"] == "VERIFYING"
    assert action(home, aid)["status"] == expected


def test_viewer_and_exports(rig):
    home, _, _, client = rig
    iid = open_incident(home)
    assert client.get("/api/incidents").status_code == 401
    csrf = login(home, client, "viewer")
    assert client.get("/api/incidents").json()[0]["id"] == iid
    assert post(client, "/lab", csrf, scenario="unhealthy").status_code == 403
    assert client.get("/audit").status_code == 200
    assert client.get("/api/reports/" + iid).json()["unverified_hypothesis"] is None
    assert "detection_after_maturity_s" in client.get("/api/benchmarks.csv").text


def test_login_direct_navigation_and_retry(rig):
    home, _, _, client = rig
    assert "Local access key" in client.get("/login").text
    failed = client.post(
        "/login", data={"key": "invalid-demo-input"}, headers={"Origin": "http://127.0.0.1:8000"}
    )
    assert failed.status_code == 403 and 'role="alert"' in failed.text
    assert 'type="password"' in failed.text and "invalid-demo-input" not in failed.text
    assert client.get("/api/incidents").status_code == 401
    login(home, client, "viewer")
    assert client.get("/login").headers["location"] == "/"
