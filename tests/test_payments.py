import json

from fastapi.testclient import TestClient

from phoenix.core import BASE, database
from phoenix.demo import create_demo


def test_simulated_transactions_metrics_logs_and_faults(home):
    key = "disposable-test-key"
    with TestClient(create_demo(home, key), base_url=BASE) as app:
        assert app.get("/health").json()["status"] == "HEALTHY"
        paid = app.post("/payments", json={"amount_cents": 250, "discount_cents": 40})
        assert paid.json()["amount_cents"] == 210
        assert paid.json()["simulated"] is True
        assert app.post("/payments", json={"amount_cents": -1}).status_code == 422
        assert app.post("/payments", json={"amount_cents": 100, "card": "dummy"}).status_code == 422
        assert app.post("/test/faults/unhealthy").status_code == 403
        headers = {"X-Demo-Key": key}
        assert app.post("/test/faults/missing_discount", headers=headers).status_code == 500
        assert app.post("/test/faults/payment_error", headers=headers).status_code == 200
        assert app.post("/test/canary", headers=headers).status_code == 500
        assert "payment_errors_total 2.0" in app.get("/metrics").text
        app.post("/test/faults/metrics_paused", headers=headers)
        assert app.get("/metrics").status_code == 503
        app.post("/test/faults/unhealthy", headers=headers)
        assert app.get("/health").status_code == 503
    with database(home.demo) as db:
        rows = db.execute("SELECT * FROM payments").fetchall()
    assert len(rows) == 1 and rows[0]["request_id"] == paid.json()["request_id"]
    assert (
        json.loads(home.logs.read_text().splitlines()[0])["request_id"] == paid.json()["request_id"]
    )
