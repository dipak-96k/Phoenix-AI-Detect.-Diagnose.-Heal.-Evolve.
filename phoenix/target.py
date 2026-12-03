"""Supervise only the child process created for the fixed loopback target."""

import hmac
import os
import secrets
import subprocess
import sys
import threading
import time

import httpx
from prometheus_client.parser import text_string_to_metric_families

from .core import BASE, TARGET, Home, proof


class TargetUnavailable(RuntimeError):
    pass


class Target:
    def __init__(self, home: Home):
        self.home = home
        self.process = None
        self.key = ""
        self.lock = threading.RLock()
        self.client = httpx.Client(
            base_url=BASE, trust_env=False, follow_redirects=False, timeout=2
        )

    def start(self):
        with self.lock:
            if self.process is not None and self.process.poll() is None:
                raise TargetUnavailable("The managed demo is already running")
            self.key = secrets.token_hex(32)
            env = dict(os.environ, PHOENIX_CHILD_KEY=self.key)
            self.process = subprocess.Popen(
                [sys.executable, "-m", "phoenix", "_demo", str(self.home.root)],
                env=env,
                stdin=subprocess.PIPE,
            )
            for _ in range(100):
                try:
                    self.authorize()
                    return
                except TargetUnavailable:
                    if self.process.poll() is not None:
                        break
                    time.sleep(0.1)
            self.stop()
            raise TargetUnavailable("Could not acquire 127.0.0.1:8001 for the payment demo")

    def stop(self):
        with self.lock:
            child = self.process
            if child is not None:
                if child.stdin:
                    child.stdin.close()
                try:
                    child.wait(timeout=4)
                except subprocess.TimeoutExpired:
                    child.terminate()
                    child.wait(timeout=3)
            self.process = None

    def close(self):
        self.stop()
        self.client.close()

    def authorize(self):
        with self.lock:
            if self.process is None or self.process.poll() is not None:
                raise TargetUnavailable("Managed demo child is offline")
            nonce = secrets.token_hex(16)
            try:
                response = self.client.get("/identity", params={"nonce": nonce})
                response.raise_for_status()
                data = response.json()
                if data["service"] == TARGET and hmac.compare_digest(
                    data["proof"], proof(self.key, nonce)
                ):
                    return data["instance"]
            except (httpx.HTTPError, ValueError, KeyError, TypeError):
                pass
            raise TargetUnavailable("Demo identity check failed")

    def observe(self):
        with self.lock:
            instance = self.authorize()
            health = self.client.get("/health")
            if health.status_code not in (200, 503) or health.json().get("service") != TARGET:
                raise TargetUnavailable("Invalid health response")
            metrics = self.client.get("/metrics")
            counts = [None, None, None]
            if metrics.status_code == 200:
                values = {
                    s.name: s.value
                    for family in text_string_to_metric_families(metrics.text)
                    for s in family.samples
                }
                counts = [
                    values[k]
                    for k in (
                        "payment_requests_total",
                        "payment_errors_total",
                        "payment_latency_seconds_sum",
                    )
                ]
            return (int(health.status_code == 200), *counts, health.json()["revision"], instance)

    def simulate(self, scenario):
        with self.lock:
            self.authorize()
            response = self.client.post(
                "/test/faults/" + scenario, headers={"X-Demo-Key": self.key}
            )
            if scenario != "missing_discount":
                response.raise_for_status()
            return response.status_code

    def canary(self, missing_discount=False):
        with self.lock:
            self.authorize()
            response = self.client.post(
                "/test/canary",
                params={"missing_discount": missing_discount},
                headers={"X-Demo-Key": self.key},
            )
            if response.status_code != 200:
                return False
            payment = response.json()
            return (
                isinstance(payment, dict)
                and payment.get("outcome") == "OK"
                and payment.get("amount_cents") == 100
            )

    def restart(self):
        with self.lock:
            self.authorize()
            self.stop()
            self.start()
