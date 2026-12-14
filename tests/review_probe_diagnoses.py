"""Run explicitly with pytest and a local Ollama model. Each case uses a new demo database.

Review the returned text against three questions: Does it report both probe observations
correctly? Does it avoid an unsupported cause or payment outage? Does it recommend comparing
the health and metrics endpoints? Assertions cover the fixtures, citations and recovery audit.
"""

import json

import pytest

from conftest import login, post


@pytest.mark.parametrize(
    "faults,prior_error",
    [
        pytest.param(("unhealthy",), False, id="health-after-successful-traffic"),
        pytest.param(("metrics_paused",), True, id="metrics-after-pricing-error"),
        pytest.param(("unhealthy", "metrics_paused"), False, id="both-probes-fail"),
        pytest.param(("unhealthy",), True, id="health-after-pricing-error"),
    ],
)
def test_probe_diagnosis(rehearsal, faults, prior_error, record_property):
    dashboard, advance = rehearsal
    target = dashboard.app.state.engine.target
    csrf = login(target.home, dashboard, "operator")
    payment = {"amount_cents": 800, "discount_cents": 50}
    for _ in range(3):
        assert target.client.post("/payments", json=payment).json()["amount_cents"] == 750
    if prior_error:
        fault = target.client.post("/payments", json={**payment, "discount_cents": None})
        assert fault.status_code == 500 and fault.json()["outcome"] == "DISCOUNT_TYPE_ERROR"
    advance(5)
    for name in faults:
        assert post(dashboard, "/lab", csrf, scenario=name).status_code == 303
    advance(10)

    health = target.client.get("/health").status_code
    metrics = target.client.get("/metrics").status_code
    assert health == (503 if "unhealthy" in faults else 200)
    assert metrics == (503 if "metrics_paused" in faults else 200)
    # Independent outcome for assessing any claim that ordinary payments failed.
    control = target.client.post("/payments", json=payment)
    assert control.status_code == 200 and control.json()["amount_cents"] == 750
    incident, = dashboard.get("/api/incidents").json()
    assert incident["kind"] == ("telemetry_stale" if metrics == 503 else "health_failure")
    incident_id = incident["id"]
    assert post(dashboard, f"/incidents/{incident_id}/investigate", csrf, task="diagnose").status_code == 303
    report = dashboard.get(f"/api/reports/{incident_id}").json()
    assert report["status"] == "HYPOTHESIS_READY"
    assert report["actions"] == [] and report["recovery_budget"]["used"] == 0
    observation, = [item for item in report["observed"] if item["id"] == "metric:1"]
    assert observation["health"] == int(health == 200)
    assert observation["requests"] == (3 + int(prior_error) if metrics == 200 else None)
    logs = [item for item in report["observed"] if item["id"].startswith("log:")]
    assert [item["code"] for item in logs] == (["DISCOUNT_TYPE_ERROR"] if prior_error else [])
    answer = report["unverified_hypothesis"]
    allowed_refs = {item["id"] for item in [observation, *logs]}
    assert answer["evidence_refs"] and set(answer["evidence_refs"]) <= allowed_refs

    record_property("probe_review", json.dumps({
        "incident": incident_id, "kind": incident["kind"], "faults": faults,
        "health_http": health, "metrics_http": metrics, "control_payment_http": control.status_code,
        "observed": [observation, *logs], "hypothesis": answer, "executions": report["recovery_budget"]["used"],
    }))
