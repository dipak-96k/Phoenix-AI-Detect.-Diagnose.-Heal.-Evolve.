"""Exercise the FastAPI dashboard and payment service in memory with disposable state."""

import json
import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from conftest import login, open_incident, post
from phoenix.core import BASE, WEB, database
from phoenix.demo import create_demo
from phoenix.target import Target
from phoenix.web import create_app


@pytest.mark.parametrize("fault", [False, True], ids=["recovered", "still-failing"])
def test_dashboard_recovery_walkthrough(home, monkeypatch, record_property, fault):
    iid = open_incident(home, "payment_errors")
    target = Target(home)
    target.client.close()
    # In-process ASGI transport replaces the child process and loopback sockets.
    # Both applications use their normal routes, Git, identity check and SQLite.
    target.process = SimpleNamespace(poll=lambda: None)
    target.key = "disposable-child-key"
    with (
        TestClient(create_demo(home, target.key), base_url=BASE) as payments,
        TestClient(
            create_app(home, target, background=False), base_url=WEB, follow_redirects=False
        ) as dashboard,
    ):
        target.client = payments
        payment = {"amount_cents": 250, "discount_cents": None}
        failed = payments.post("/payments", json=payment)
        assert failed.status_code == 500 and failed.json()["outcome"] == "DISCOUNT_TYPE_ERROR"
        with database(home.db, True) as db:
            db.execute(
                "UPDATE incidents SET evidence=? WHERE id=?",
                (
                    json.dumps(
                        [
                            {
                                "id": "log:" + failed.json()["request_id"],
                                "code": "DISCOUNT_TYPE_ERROR",
                            }
                        ]
                    ),
                    iid,
                ),
            )
        if fault:
            target.simulate("payment_error")
        original = home.config()["revision"]
        csrf = login(home, dashboard, "approver")
        report_url = "/api/reports/" + iid

        def propose_rollback():
            assert (
                post(dashboard, f"/incidents/{iid}/propose", csrf, operation="rollback").status_code
                == 303
            )
            return dashboard.get(report_url).json()["actions"][0]

        pending = propose_rollback()
        assert (
            post(
                dashboard,
                "/actions/" + pending["id"] + "/reject",
                csrf,
                fingerprint=pending["fingerprint"],
            ).status_code
            == 303
        )
        assert home.config()["revision"] == original
        rejected = dashboard.get(report_url).json()
        assert rejected["status"] == "REJECTED" and rejected["recovery_budget"]["used"] == 0
        pending = propose_rollback()
        approve = "/actions/" + pending["id"] + "/approve"
        assert post(dashboard, approve, csrf, fingerprint=pending["fingerprint"]).status_code == 303
        assert post(dashboard, approve, csrf, fingerprint=pending["fingerprint"]).status_code == 409
        post_action = dashboard.get(report_url).json()
        start = post_action["actions"][0]["completed"]
        assert home.config()["revision"] == json.loads(pending["payload"])["to_revision"]
        assert post_action["status"] == "VERIFYING_HEALTH"
        window = 60 if fault else 20
        engine = dashboard.app.state.engine
        for offset in range(5, window + 1, 5):
            monkeypatch.setattr(time, "time", lambda: start + offset)
            engine.tick()
            if offset < window:
                assert dashboard.get(report_url).json()["status"] == "VERIFYING_HEALTH"
        report = dashboard.get(report_url).json()
        result = payments.post("/payments", json=payment)
        expected = "ESCALATED" if fault else "RESOLVED"
        assert report["status"] == expected
        if fault:
            assert result.status_code == 500
        else:
            assert result.status_code == 200 and result.json()["amount_cents"] == 250
        observed = [
            json.loads(e["detail"])
            for e in report["timeline"]
            if e["event"] == "health_observation"
        ]
        assert observed[-1]["healthy_intervals"] == (0 if fault else 3)
        assert observed[-1]["same_instance"] and observed[-1]["same_revision"]
        events = [e["event"] for e in report["timeline"]]
        assert all(
            e["actor"] == "local-approver"
            for e in report["timeline"]
            if e["event"] in {"action_proposed", "approved", "rejected"}
        )
        assert events.count("execution_started") == events.count("approved") == 1
        assert (
            events.index("rejected") < events.index("approved") < events.index("execution_started")
        )
        record_property(
            "phase6_case",
            json.dumps(
                {
                    "case": (
                        "persistent payment errors" if fault else "rollback fixes null discount"
                    ),
                    "operation": "rollback",
                    "incident_status": report["status"],
                    "actions": [a["status"] for a in reversed(report["actions"])],
                    "executions_after_rejection": rejected["recovery_budget"]["used"],
                    "executions_after_duplicate_submission": events.count("execution_started"),
                    "post_recovery_payment_http": result.status_code,
                    "last_health_observation": observed[-1],
                    "audit_events": events,
                }
            ),
        )
