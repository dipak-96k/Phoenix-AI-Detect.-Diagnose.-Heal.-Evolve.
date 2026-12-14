"""Opt-in acceptance check with a standalone Prometheus and a disposable payment demo."""

import os
import shutil
import socket
import subprocess
import time
from contextlib import closing
from pathlib import Path

import httpx
import pytest

from phoenix.core import BASE, TARGET
from phoenix.target import Target


CONFIG = Path(__file__).resolve().parents[1] / "ops" / "prometheus.yml"
QUERY = (
    '{job="demo-payment",instance="127.0.0.1:8001",'
    '__name__=~"up|payment_requests_total|payment_errors_total"}'
)


def wait_for_scrape(client, collector, expected_count, log_path):
    deadline = time.monotonic() + 60
    expected = {"up": 1, "payment_requests_total": expected_count, "payment_errors_total": 0}
    values = {}
    while time.monotonic() < deadline:
        if collector.poll() is not None:
            pytest.fail(f"Prometheus exited early. {log_path.read_text(errors='replace')[-2000:]}")
        try:
            response = client.get("/api/v1/query", params={"query": QUERY})
        except httpx.ConnectError:
            response = None  # The collector may still be opening its listener.
        if response is not None and response.status_code != 503:
            response.raise_for_status()
            samples = response.json()["data"]["result"]
            values = {s["metric"]["__name__"]: float(s["value"][1]) for s in samples}
            if values == expected:
                return
        time.sleep(0.5)
    pytest.fail(f"Expected Prometheus samples {expected}, last samples were {values}")


@pytest.mark.skipif(not os.environ.get("PHOENIX_PROMETHEUS"), reason="opt-in standalone Prometheus")
def test_standalone_prometheus_observes_payment(home, tmp_path):
    executable = shutil.which(os.environ["PHOENIX_PROMETHEUS"])
    assert executable, "Set PHOENIX_PROMETHEUS to the Prometheus server executable"
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    address = f"127.0.0.1:{port}"
    log_path = tmp_path / "prometheus.log"
    with (
        closing(Target(home)) as target,
        httpx.Client(base_url=f"http://{address}", trust_env=False, timeout=3) as client,
        log_path.open("wb") as log,
    ):
        target.start()
        collector = subprocess.Popen(
            [
                executable,
                f"--config.file={CONFIG}",
                f"--web.listen-address={address}",
                f"--storage.tsdb.path={tmp_path / 'tsdb'}",
                "--storage.tsdb.retention.time=1d",
            ],
            cwd=tmp_path,
            env=dict(os.environ, GOMAXPROCS="1"),
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        try:
            wait_for_scrape(client, collector, 0, log_path)
            target.authorize()
            payment = target.client.post(
                "/payments", json={"amount_cents": 500, "discount_cents": 50}
            )
            payment.raise_for_status()
            receipt = payment.json()
            assert receipt["simulated"] and receipt["amount_cents"] == 450
            wait_for_scrape(client, collector, 1, log_path)
            response = client.get("/api/v1/targets", params={"state": "active"})
            response.raise_for_status()
            active, = response.json()["data"]["activeTargets"]
            assert active["scrapePool"] == TARGET and active["scrapeUrl"] == BASE + "/metrics"
            assert active["health"] == "up" and not active["lastError"]
            print(
                f"{active['scrapeUrl']} UP, interval {active['scrapeInterval']}, "
                f"last scrape {active['lastScrape']}. Payment requests 0 -> 1, payment errors 0."
            )
        finally:
            if collector.poll() is None:
                collector.terminate()
                try:
                    collector.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    collector.kill()
                    collector.wait(timeout=5)
