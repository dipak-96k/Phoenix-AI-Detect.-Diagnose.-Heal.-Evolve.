"""Trusted test program sent to the disposable Python container on standard input."""

import json
import os
import sys
import unittest
from pathlib import Path


def inspect_isolation():
    groups = Path("/sys/fs/cgroup")
    if (groups / "cgroup.controllers").exists():
        quota, period = (groups / "cpu.max").read_text().split()
        memory = (groups / "memory.max").read_text().strip()
        pids = (groups / "pids.max").read_text().strip()
    else:
        quota = (groups / "cpu/cpu.cfs_quota_us").read_text().strip()
        period = (groups / "cpu/cpu.cfs_period_us").read_text().strip()
        memory = (groups / "memory/memory.limit_in_bytes").read_text().strip()
        pids = (groups / "pids/pids.max").read_text().strip()

    status = dict(line.split(":", 1) for line in Path("/proc/self/status").read_text().splitlines())
    mounts = (line.split() for line in Path("/proc/mounts").read_text().splitlines())
    root_options = next(mount[3].split(",") for mount in mounts if mount[1] == "/")
    return {
        "non_root": os.getuid() == 65534 and os.getgid() == 65534,
        "capabilities_dropped": int(status["CapEff"], 16) == 0,
        "no_new_privileges": int(status["NoNewPrivs"]) == 1,
        "read_only_root": "ro" in root_options,
        "network_disabled": os.listdir("/sys/class/net") == ["lo"],
        "environment_cleared": set(os.environ) <= {"PATH", "LC_ALL", "LC_CTYPE"},
        "memory_bounded": memory.isdigit() and 0 < int(memory) <= 128 * 1024**2,
        "cpu_bounded": quota.isdigit() and 0 < int(quota) / int(period) <= 0.5,
        "processes_bounded": pids.isdigit() and 0 < int(pids) <= 32,
    }


class PricingTests(unittest.TestCase):
    def test_normal(self):
        self.assertEqual(self.payable(250, 0), 250)

    def test_discount(self):
        self.assertEqual(self.payable(250, 40), 210)

    def test_missing(self):
        self.assertEqual(self.payable(250, None), 250)


def run(source):
    isolation = inspect_isolation()
    if not all(isolation.values()):
        sys.exit(2)
    namespace = {}
    exec(compile(source, "payment_rule.py", "exec"), namespace)
    PricingTests.payable = staticmethod(namespace["payable"])
    result = unittest.TestResult()
    unittest.defaultTestLoader.loadTestsFromTestCase(PricingTests).run(result)
    failures = [test.id() for test, _ in result.failures + result.errors]
    print(json.dumps({"tests": result.testsRun, "failures": failures, "isolation": isolation}))
    sys.exit(0 if result.wasSuccessful() else 1)
