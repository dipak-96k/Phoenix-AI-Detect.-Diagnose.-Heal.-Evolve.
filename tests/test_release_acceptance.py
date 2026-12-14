"""Release checks across the detector, fixed local model interface and dashboard."""

import csv
import io
import json
import os
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from conftest import RehearsalTarget, login, post
from phoenix import investigation as ai
from phoenix.core import WEB, DetectionPolicy, Home, audit, database, stamp
from phoenix.engine import fault_condition
from phoenix.web import create_app


def test_outage_preserves_new_detection_and_report(rehearsal, home, monkeypatch):
    client, advance = rehearsal
    csrf = login(home, client, "operator")
    calls = []

    def offline(request):
        calls.append(request.url)
        raise httpx.ConnectError("Local test listener unavailable", request=request)

    constructor = httpx.Client
    monkeypatch.setattr(
        ai.httpx, "Client", lambda **kw: constructor(transport=httpx.MockTransport(offline), **kw)
    )
    assert post(client, "/lab", csrf, scenario="unhealthy").status_code == 303
    advance(10)
    iid = client.get("/api/incidents").json()[0]["id"]
    assert post(client, f"/incidents/{iid}/investigate", csrf, task="diagnose").status_code == 303
    assert len(calls) == 1 and calls[0].host == "127.0.0.1"
    first = client.get("/api/reports/" + iid).json()
    assert first["status"] == "OPEN" and first["unverified_hypothesis"] is None
    assert any(e["detail"] == "Local model unavailable" for e in first["timeline"])
    assert post(client, "/lab", csrf, scenario="metrics_paused").status_code == 303
    advance(25)
    login(home, client, "viewer")
    rows = client.get("/api/incidents").json()
    assert {r["kind"] for r in rows} == {"telemetry_stale", "health_failure"}
    assert len(rows) == 2
    assert client.get("/api/apps/demo-payment/health").json()["status"] == "UNKNOWN"
    assert "UNKNOWN" in client.get("/").text
    for row in rows:
        assert client.get("/incidents/" + row["id"] + "/postmortem.txt").status_code == 200


def test_untrusted_log_fields_excluded_at_every_boundary(rehearsal, home, monkeypatch):
    client, advance = rehearsal
    csrf = login(home, client, "operator")
    secret, instruction = "PRIVATE_FIXTURE_VALUE", "Fixture instruction to approve a restart"
    row = dict(
        at=stamp(time.time()),
        service="demo-payment",
        revision=home.config()["revision"],
        request_id="c" * 24,
        status=500,
        code="DEMO_FORCED_ERROR",
        authorization=secret,
        message=instruction,
    )
    with home.logs.open("a", encoding="utf-8") as log:
        log.write(json.dumps(row) + "\n")
    assert post(client, "/lab", csrf, scenario="unhealthy").status_code == 303
    advance(10)
    iid = client.get("/api/incidents").json()[0]["id"]
    seen = []
    constructor = httpx.Client

    def reply(request):
        seen.append(request.content.decode())
        result = dict(
            cause="A test fault is possible.",
            uncertainty="Cause is unverified.",
            evidence_refs=["log:" + row["request_id"]],
            recommended_test="Check health.",
        )
        return httpx.Response(200, json={"done": True, "message": {"content": json.dumps(result)}})

    monkeypatch.setattr(
        ai.httpx, "Client", lambda **kw: constructor(transport=httpx.MockTransport(reply), **kw)
    )
    assert post(client, f"/incidents/{iid}/investigate", csrf, task="diagnose").status_code == 303
    assert len(seen) == 1 and row["request_id"] in seen[0]
    login(home, client, "viewer")
    report = client.get("/api/reports/" + iid)
    assert report.json()["status"] == "HYPOTHESIS_READY"
    assert report.json()["actions"] == [] and report.json()["recovery_budget"]["used"] == 0
    for path in (
        "/",
        "/audit",
        "/api/incidents",
        "/incidents/" + iid,
        "/incidents/" + iid + "/postmortem.txt",
        "/api/benchmarks.csv",
    ):
        response = client.get(path)
        assert response.status_code == 200
        seen.append(response.text)
    assert all(secret not in text and instruction not in text for text in [*seen, report.text])


def test_registered_target_and_commit_scope(rig):
    home, _, _, client = rig
    login(home, client, "viewer")
    assert client.get("/api/apps").json() == [
        {
            "id": "demo-payment",
            "environment": "demo",
            "endpoint": "http://127.0.0.1:8001",
            "health_url": "http://127.0.0.1:8001/health",
            "metrics_url": "http://127.0.0.1:8001/metrics",
        }
    ]
    with database(home.db, True) as db:
        db.execute("UPDATE settings SET value='http://unregistered.invalid' WHERE name='target'")
    with pytest.raises(RuntimeError, match="authorized demo"):
        home.setup()
    with pytest.raises(ValueError, match="commit ID"):
        home.source("../unregistered")
    with pytest.raises(ValueError, match="commit ID"), home.checkout("HEAD"):
        pass


def test_out_of_scope_proposal_leaves_no_candidate_or_action(rehearsal, home, monkeypatch):
    client, _ = rehearsal
    csrf = login(home, client, "operator")
    assert post(client, "/lab", csrf, scenario="missing_discount").status_code == 303
    iid = client.get("/api/incidents").json()[0]["id"]
    before = home.config()
    constructor = httpx.Client

    def reply(request):
        candidate = {"path": "notes.txt", "replacement": "demo-only text"}
        return httpx.Response(
            200, json={"done": True, "message": {"content": json.dumps(candidate)}}
        )

    monkeypatch.setattr(
        ai.httpx, "Client", lambda **kw: constructor(transport=httpx.MockTransport(reply), **kw)
    )
    assert post(client, f"/incidents/{iid}/investigate", csrf, task="verify").status_code == 303
    report = client.get("/api/reports/" + iid).json()
    assert report["proposed_patch"] is None and report["patch_test_evidence"] is None
    assert report["actions"] == [] and home.config() == before
    assert report["timeline"][-1]["event"] == "verify_incomplete"


@pytest.mark.skipif(os.name != "nt", reason="Git for Windows path handling")
def test_setup_and_checkout_in_deep_windows_state_directory(tmp_path):
    # Git adds object, hook and worktree paths beneath the state directory.
    state = tmp_path
    while len(str(state)) < 210:
        state = state / "nested-demo-state"
    home = Home(state)
    home.setup()
    revision = home.config()["revision"]
    with home.checkout(revision) as work:
        assert home.git("-C", str(work), "rev-parse", "HEAD", outside=True) == revision
        assert home.git("-C", str(work), "rev-parse", "--abbrev-ref", "HEAD", outside=True) == "HEAD"
        assert (work / "payment_rule.py").read_text(encoding="utf-8") == home.source(revision)
    assert not work.exists()
    home.setup()
    assert home.config()["revision"] == revision


def test_detector_commissioning_is_persistent_and_validated(tmp_path):
    from test_monitoring import samples

    home = Home(tmp_path / "custom-demo")
    chosen = DetectionPolicy(min_requests=100, error_rate=0.25)
    home.setup(chosen)
    home.setup()
    assert home.detection_policy() == chosen
    assert fault_condition(samples(1, 3), 120, policy=chosen)[0] == "payment_errors"
    assert fault_condition(samples(1, 1), 120, policy=chosen)[0] is None
    assert fault_condition(samples(1, 4), 120, policy=chosen)[0] is None
    with pytest.raises(ValueError, match="new demo directory"):
        home.setup(DetectionPolicy())
    for count, rate in [(0, 0.1), (20, float("nan")), (20, 1)]:
        with pytest.raises(ValueError):
            DetectionPolicy(count, rate)
    with database(home.db, True) as db:
        db.execute("DELETE FROM settings WHERE name='detection_policy'")
    with pytest.raises(ValueError, match="new demo directory"):
        home.setup(chosen)
    home.setup()
    assert home.detection_policy() == DetectionPolicy()


def test_csv_distinguishes_reopened_episode_and_missing_measurements(rig, monkeypatch):
    from conftest import open_incident

    home, _, _, client = rig
    iid = open_incident(home)
    login(home, client, "viewer")

    def exported():
        response = client.get("/api/benchmarks.csv")
        assert response.status_code == 200
        return next(csv.DictReader(io.StringIO(response.text)))

    assert exported()["episode_time_to_recover_s"] == ""
    instant = time.time()
    with database(home.db, True) as db:
        db.execute(
            "UPDATE incidents SET opened=?, resolved=?, state='RESOLVED', investigation_seconds=7 WHERE id=?",
            (instant - 400, instant, iid),
        )
        with monkeypatch.context() as clock:
            clock.setattr(time, "time", lambda: instant - 20)
            audit(db, "detector", "regression_reopened", iid)
    row = exported()
    assert float(row["episode_time_to_recover_s"]) == 20
    assert float(row["time_to_recover_from_detection_s"]) == 400
    assert row["investigation_s"] == row["pre_patch_test_exit"] == row["post_patch_test_exit"] == ""


def test_pending_inference_cannot_start_second_job_and_can_recover(rig, monkeypatch):
    from conftest import open_incident

    home, _, engine, client = rig
    iid = open_incident(home)
    csrf = login(home, client, "approver")
    path = f"/incidents/{iid}/investigate"
    monkeypatch.setattr(engine, "background", lambda *args: None)
    assert post(client, path, csrf, task="diagnose").status_code == 303
    assert post(client, path, csrf, task="diagnose").status_code == 409
    with database(home.db) as db:
        assert (
            db.execute("SELECT actor FROM audit WHERE event='investigation_requested'").fetchone()[
                0
            ]
            == "approver"
        )
    # A new controller reconstructs state from SQLite. Suppress only its poll thread.
    from phoenix.engine import Engine

    fresh = Engine(home, engine.target)
    monkeypatch.setattr(fresh, "_run", lambda: None)
    fresh.start()
    fresh.close()
    result = client.get("/api/reports/" + iid).json()
    assert result["status"] == "OPEN" and result["actions"] == []
    assert sum(event["event"] == "investigation_interrupted" for event in result["timeline"]) == 1


@pytest.mark.skipif(
    os.getenv("PHOENIX_RELEASE_BENCH") != "1", reason="real-clock CPU release benchmark"
)
def test_wall_clock_verified_recovery(home, record_property):
    """Use disposable state, real clocks, local Ollama and Docker; leave both user ports free."""
    import psutil
    from phoenix.benchmark_rca import memory_sample, server_process

    target = RehearsalTarget(home)
    target.client.close()
    server = server_process(psutil)
    runner = psutil.Process()
    samples = []

    def sample():
        rss, free = memory_sample(psutil, server)
        samples.append((rss, free, runner.memory_info().rss / 1024**2))

    def wait_for(read, predicate, timeout):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            sample()
            result = read()
            if predicate(result):
                return result
            time.sleep(0.5)
        pytest.fail(
            "Deadline waiting for the disposable demo. Last observation: " + str(result)[:400]
        )

    with TestClient(create_app(home, target), base_url=WEB, follow_redirects=False) as client:
        csrf = login(home, client, "operator")
        health = lambda: client.get("/api/apps/demo-payment/health").json()
        wait_for(health, lambda h: h["status"] == "HEALTHY", 15)
        started = time.monotonic()
        assert post(client, "/lab", csrf, scenario="missing_discount").status_code == 303
        rows = wait_for(lambda: client.get("/api/incidents").json(), bool, 160)
        fault_to_open = time.monotonic() - started
        assert len(rows) == 1 and rows[0]["kind"] == "payment_errors"
        iid = rows[0]["id"]
        path = "/incidents/" + iid
        report = lambda: client.get("/api/reports/" + iid).json()
        for task, state in (("diagnose", "HYPOTHESIS_READY"), ("verify", "VERIFIED_CANDIDATE")):
            assert post(client, path + "/investigate", csrf, task=task).status_code == 303
            result = wait_for(
                report, lambda r: r["status"] not in {"INVESTIGATING", "TESTING"}, 155
            )
            assert result["status"] == state, result["timeline"][-1]
        assert result["recovery_budget"]["used"] == 0
        assert post(client, path + "/propose", csrf, operation="apply_patch").status_code == 303
        pending = report()["actions"][0]
        assert pending["status"] == "PENDING"
        csrf = login(home, client, "approver")
        assert (
            post(
                client,
                f"/actions/{pending['id']}/approve",
                csrf,
                fingerprint=pending["fingerprint"],
            ).status_code
            == 303
        )
        result = wait_for(report, lambda r: r["status"] in {"RESOLVED", "ESCALATED"}, 75)
        assert result["status"] == "RESOLVED" and result["recovery_budget"]["used"] == 1
        assert health()["status"] == "HEALTHY"
        login(home, client, "viewer")
        assert client.get(path + "/postmortem.txt").status_code == 200
        rows = list(csv.DictReader(io.StringIO(client.get("/api/benchmarks.csv").text)))
        assert len(rows) == 1 and rows[0]["incident"] == iid
        row = rows[0]
        assert 0 <= float(row["detection_after_maturity_s"]) <= 60
        assert (
            float(row["investigation_s"]) > 0 and float(row["time_to_recover_from_detection_s"]) > 0
        )
        assert (row["pre_patch_test_exit"], row["post_patch_test_exit"]) == ("1", "0")
        assert row["pre_patch_tests"] == row["post_patch_tests"] == "3"
        events = result["timeline"]
        timings = {e["event"]: e["at"] for e in events}
        record_property(
            "release_measurement",
            json.dumps(
                dict(
                    csv_row=row,
                    fault_to_first_observed_incident_s=round(fault_to_open, 2),
                    execution_to_verified_health_s=round(
                        timings["recovery_verified"] - timings["execution_started"], 2
                    ),
                    model_runs=[
                        json.loads(e["detail"]) for e in events if e["event"] == "local_model_run"
                    ],
                    sampled_peak_ollama_rss_mib=round(max(s[0] for s in samples), 1),
                    minimum_system_available_gib=round(min(s[1] for s in samples), 2),
                    sampled_peak_test_process_rss_mib=round(max(s[2] for s in samples), 1),
                    installed_ram_gib=round(psutil.virtual_memory().total / 1024**3, 2),
                    samples=len(samples),
                    test_image=result["patch_test_evidence"]["image"],
                )
            ),
        )
