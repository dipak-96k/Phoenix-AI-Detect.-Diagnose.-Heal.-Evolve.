"""Run all four exercises on disposable FastAPI apps, SQLite databases and Git history."""

import json
import os
import time

import pytest

from conftest import login, post


def test_viewer_sees_last_successful_scrape_after_collector_stops(rig, monkeypatch):
    home, _, engine, client = rig
    assert client.get("/incidents/unknown/postmortem.txt").status_code == 401
    login(home, client, "viewer")
    url = "/api/apps/demo-payment/health"
    assert client.get(url).json()["last_successful_scrape"] is None
    engine.tick()
    last_scrape = client.get(url).json()["last_successful_scrape"]
    monkeypatch.setattr(time, "time", lambda: last_scrape + 20)
    data = client.get(url).json()
    assert data["last_successful_scrape"] == last_scrape
    assert data["status"] == data["freshness"] == "UNKNOWN"


@pytest.mark.parametrize(
    "scenario,kind",
    [
        ("payment_error", "payment_errors"),
        ("metrics_paused", "telemetry_stale"),
        ("unhealthy", "health_failure"),
        ("missing_discount", "payment_errors"),
    ],
)
def test_four_dashboard_exercises(rehearsal, home, scenario, kind, record_property):
    client, advance = rehearsal
    csrf = login(home, client, "operator")
    health_path = "/api/apps/demo-payment/health"
    baseline = client.get(health_path).json()
    revision = home.config()["revision"]
    assert baseline["freshness"] == "FRESH"
    assert post(client, "/lab", csrf, scenario=scenario).status_code == 303
    advance(10)
    incidents = client.get("/api/incidents").json()
    assert len(incidents) == 1 and incidents[0]["kind"] == kind
    iid = incidents[0]["id"]
    path = "/incidents/" + iid
    report_url = "/api/reports/" + iid
    expected = {
        "payment_error": "One sustained payment-error incident with a forced-error log.",
        "metrics_paused": "Unknown freshness with the previous successful scrape retained.",
        "unhealthy": "Rejection runs nothing; one newly approved restart recovers the service.",
        "missing_discount": "An explicit null discount produces a cited, reproducible pricing defect.",
    }[scenario]
    health = client.get(health_path).json()
    if scenario == "metrics_paused":
        assert health["status"] == health["freshness"] == "UNKNOWN"
        assert health["last_successful_scrape"] == baseline["last_successful_scrape"]
        assert "UNKNOWN" in client.get("/").text
    if scenario == "unhealthy":
        assert health["status"] == "UNHEALTHY" and health["freshness"] == "FRESH"
        for decision in ("reject", "approve"):
            assert post(client, path + "/propose", csrf, operation="restart").status_code == 303
            pending = client.get(report_url).json()["actions"][0]
            csrf = login(home, client, "approver")
            assert (
                post(
                    client,
                    f"/actions/{pending['id']}/{decision}",
                    csrf,
                    fingerprint=pending["fingerprint"],
                ).status_code
                == 303
            )
            if decision == "reject":
                assert client.get(report_url).json()["recovery_budget"]["used"] == 0
        advance(25)
    if scenario == "missing_discount" and os.getenv("PHOENIX_VERIFY_DEMO") == "1":
        assert post(client, path + "/investigate", csrf, task="verify").status_code == 303
        assert client.get(report_url).json()["status"] == "VERIFIED_CANDIDATE"

    login(home, client, "viewer")
    report = client.get(report_url).json()
    page = client.get(path)
    export = client.get(path + "/postmortem.txt")
    assert page.status_code == export.status_code == 200
    assert 'filename="phoenix-' in export.headers["content-disposition"]
    assert (
        iid in export.text
        and "Timeline (UTC)" in export.text
        and "Unverified explanations" in export.text
    )
    assert "Download postmortem" in page.text and "Request approval" not in page.text
    codes = sorted({e["code"] for e in report["observed"] if "code" in e})
    if scenario == "unhealthy":
        assert report["status"] == "RESOLVED" and report["recovery_budget"]["used"] == 1
        assert "recovery_verified" in export.text and "rejected" in export.text
    if scenario == "payment_error":
        assert codes == ["DEMO_FORCED_ERROR"] and "DEMO_FORCED_ERROR" in export.text
    if scenario == "missing_discount":
        assert codes == ["DISCOUNT_TYPE_ERROR"] and report["unverified_rule_hypothesis"]
        for ref in report["unverified_rule_hypothesis"]["evidence_refs"]:
            assert f'href="#evidence-{ref}"' in page.text and ref in export.text
        assert home.config()["revision"] == revision
    verify = report["patch_test_evidence"]
    record_property(
        "phase7_case",
        json.dumps(
            dict(
                scenario=scenario,
                expected=expected,
                incident_count=len(incidents),
                signal=kind,
                status=report["status"],
                observed_codes=codes,
                freshness_at_detection=health["freshness"],
                health_at_detection=health["status"],
                health_after=client.get(health_path).json()["status"],
                actions=[a["status"] for a in reversed(report["actions"])],
                executions=report["recovery_budget"]["used"],
                patch_tests=(
                    {"before": verify["before"], "after": verify["after"], "image": verify["image"]}
                    if verify
                    else None
                ),
            )
        ),
    )
