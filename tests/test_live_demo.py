"""Opt-in real-process acceptance check on fixed ports 8000/8001, with disposable state."""

import os
import re
import socket
import subprocess
import sys
import time
from contextlib import closing

import httpx
import pytest

from phoenix.core import BASE, WEB, Home


@pytest.mark.skipif(
    os.getenv("PHOENIX_LIVE_TEST") != "1", reason="opt-in real loopback demo, about 2 minutes"
)
def test_live_payment_window(tmp_path):
    for port in (8000, 8001):
        with closing(socket.socket()) as probe:
            probe.bind(("127.0.0.1", port))
    home = Home(tmp_path / "demo")
    with (
        (tmp_path / "server.log").open("w+") as log,
        httpx.Client(base_url=WEB, trust_env=False, follow_redirects=False, timeout=20) as client,
    ):
        proc = subprocess.Popen(
            [sys.executable, "-m", "phoenix", "run", str(home.root)],
            stdout=log,
            stderr=log,
            stdin=subprocess.DEVNULL,
        )
        try:
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                if proc.poll() is not None:
                    log.seek(0)
                    pytest.fail(log.read()[-3000:])
                try:
                    if client.get("/").status_code == 200:
                        break
                except httpx.TransportError:
                    time.sleep(0.25)
            headers = {"Origin": WEB}
            assert (
                client.post("/login", data={"key": home.login_key()}, headers=headers).status_code
                == 303
            )
            overview = client.get("/").text
            csrf = re.search('name="csrf" value="([^"]+)"', overview)[1]
            assert client.get("/api/incidents").json() == []
            payment = client.post(BASE + "/payments", json={"amount_cents": 500}).json()
            assert payment["simulated"] and payment["amount_cents"] == 500
            assert (
                client.post(
                    "/lab", data={"csrf": csrf, "scenario": "missing_discount"}, headers=headers
                ).status_code
                == 303
            )
            start = time.monotonic()
            peak_rss = 0
            try:
                import psutil
            except ImportError:
                psutil = None
            while time.monotonic() - start < 155:
                if psutil:
                    parent = psutil.Process(proc.pid)
                    processes = [parent, *parent.children(recursive=True)]
                    current_rss = 0
                    for process in processes:
                        try:
                            current_rss += process.memory_info().rss
                        except psutil.NoSuchProcess:
                            continue
                    peak_rss = max(peak_rss, current_rss)
                cases = client.get("/api/incidents").json()
                if cases:
                    break
                time.sleep(2)
            assert len(cases) == 1 and cases[0]["kind"] == "payment_errors"
            iid = cases[0]["id"]
            assert cases[0]["detected_seconds"] <= 60
            assert "DISCOUNT_TYPE_ERROR" in cases[0]["evidence"]
            assert (
                client.post(
                    f"/incidents/{iid}/propose",
                    data={"csrf": csrf, "operation": "restart"},
                    headers=headers,
                ).status_code
                == 303
            )
            report = client.get("/api/reports/" + iid).json()
            pending = report["actions"][0]
            assert pending["status"] == "PENDING"
            assert (
                client.post(
                    "/actions/" + pending["id"] + "/reject",
                    data={"csrf": csrf, "fingerprint": pending["fingerprint"]},
                    headers=headers,
                ).status_code
                == 303
            )
            report = client.get("/api/reports/" + iid).json()
            assert report["status"] == "REJECTED" and all(
                e["event"] != "execution_started" for e in report["timeline"]
            )
            duration = time.monotonic() - start
            print(
                f"Live seeded fault -> incident and rejection: {duration:.1f} s; "
                f"detection after window maturity: {cases[0]['detected_seconds']:.2f} s."
            )
            if peak_rss:
                print(
                    f"Peak sampled controller and demo RSS during fault: {peak_rss/(1024**2):.1f} MiB (no Ollama)."
                )
        except BaseException:
            log.seek(0)
            print(log.read()[-2500:])
            raise
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=8)
