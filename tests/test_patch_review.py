import json
import subprocess
from types import SimpleNamespace

import pytest
from conftest import action, login, open_incident

from phoenix import investigation as ai
from phoenix.core import STABLE, database
from phoenix.engine import Refused


def test_windows_fallback_uses_the_project_guest_and_local_socket(monkeypatch):
    monkeypatch.setattr(ai, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(ai.shutil, "which", lambda binary: binary if binary == "wsl.exe" else None)
    cmd = ai.docker_prefix()
    assert cmd[:6] == ["wsl.exe", "--distribution", "PhoenixDocker", "--cd", "/", "--exec"]
    assert cmd[-3:] == ["/usr/bin/docker", "--host", "unix:///var/run/docker.sock"]


def test_sandbox_requires_each_isolation_check(monkeypatch):
    checks = dict.fromkeys(
        [
            "non_root",
            "capabilities_dropped",
            "no_new_privileges",
            "read_only_root",
            "network_disabled",
            "environment_cleared",
            "memory_bounded",
            "cpu_bounded",
            "processes_bounded",
        ],
        True,
    )
    payload = {"tests": 3, "failures": [], "isolation": checks, "exit_code": 0}

    def docker(*args, **kwargs):
        assert "--network=none" in args and "--pull=never" in args
        assert "--read-only" in args and "--user=65534:65534" in args
        assert kwargs["timeout"] == 25
        return subprocess.CompletedProcess(args, 1, json.dumps(payload), "")

    monkeypatch.setattr(ai, "local_docker", docker)
    assert ai.sandbox(STABLE, "image")["exit_code"] == 1
    for name in list(checks):
        del checks[name]
        with pytest.raises(ValueError, match="isolation"):
            ai.sandbox(STABLE, "image")
        checks[name] = False
        with pytest.raises(ValueError, match="isolation"):
            ai.sandbox(STABLE, "image")
        checks[name] = True


def test_sandbox_timeout_removes_only_its_own_container(monkeypatch):
    names = []

    def docker(*args, **kwargs):
        if args[0] == "run":
            names.append(args[args.index("--name") + 1])
            raise subprocess.TimeoutExpired("docker", kwargs["timeout"])
        assert args == ("rm", "-f", names[0])
        names.append(args[-1])

    monkeypatch.setattr(ai, "local_docker", docker)
    with pytest.raises(subprocess.TimeoutExpired):
        ai.sandbox(STABLE, "image")
    assert len(names) == 2 and names[0].startswith("phoenix-test-")


def test_patch_evidence_survives_missing_sandbox_and_gates_application(rig, monkeypatch):
    home, target, engine, client = rig
    iid = open_incident(home, "payment_errors")
    with database(home.db, True) as db:
        db.execute(
            "UPDATE incidents SET evidence=? WHERE id=?",
            (json.dumps([{"id": "log:1", "code": "DISCOUNT_TYPE_ERROR"}]), iid),
        )
    monkeypatch.setattr(engine, "background", lambda fn, *args: fn(*args))
    monkeypatch.setattr(ai, "propose", lambda evidence: STABLE)
    engine.investigate(iid, "propose")
    login(home, client, "approver")
    report = client.get("/api/reports/" + iid).json()
    assert report["status"] == "PATCH_PROPOSED" and report["patch_test_evidence"] is None
    assert "+    return cents - (discount or 0)" in report["proposed_patch"]["diff"]
    monkeypatch.setattr(ai.shutil, "which", lambda _: None)
    engine.investigate(iid, "verify")
    with pytest.raises(Refused):
        engine.propose_action(iid, "apply_patch")
    report = client.get("/api/reports/" + iid).json()
    assert report["status"] == "PATCH_PROPOSED"

    monkeypatch.setattr(ai.shutil, "which", lambda _: "docker")

    def local_image(*args, **kwargs):
        assert args[:2] == ("image", "inspect")
        return subprocess.CompletedProcess(args, 0, "sha256:" + "7" * 64, "")

    monkeypatch.setattr(ai, "local_docker", local_image)

    def sandbox_double(source, image):
        if source == STABLE:
            return {"tests": 3, "exit_code": 0, "failures": []}
        return {"tests": 3, "exit_code": 1, "failures": ["__main__.PricingTests.test_missing"]}

    monkeypatch.setattr(ai, "sandbox", sandbox_double)
    before = home.config()
    engine.investigate(iid, "verify")
    report = client.get("/api/reports/" + iid).json()
    assert report["status"] == "VERIFIED_CANDIDATE"
    html = client.get("/incidents/" + iid).text
    assert "2 of 3" in html and "3 of 3" in html
    assert report["patch_test_evidence"]["diff_hash"] in html
    with monkeypatch.context() as unavailable:
        unavailable.setattr(ai.shutil, "which", lambda _: None)
        engine.investigate(iid, "verify")
    report = client.get("/api/reports/" + iid).json()
    assert report["patch_test_evidence"] is None
    assert report["status"] == "PATCH_PROPOSED"
    assert any(event["event"] == "previous_verification" for event in report["timeline"])
    with pytest.raises(Refused):
        engine.propose_action(iid, "apply_patch")
    engine.investigate(iid, "verify")
    aid = engine.propose_action(iid, "apply_patch")
    assert home.config() == before
    engine.decide(aid, action(home, aid)["fingerprint"], True)
    assert home.source(home.config()["revision"]) == STABLE
    assert home.config()["revision"] != before["revision"]


def test_interrupted_recovery_is_never_replayed(rig, monkeypatch):
    home, target, engine, _ = rig
    aid = engine.propose_action(open_incident(home), "restart")
    with database(home.db, True) as db:
        db.execute("UPDATE actions SET status='EXECUTING' WHERE id=?", (aid,))
    monkeypatch.setattr(engine, "_run", lambda: None)
    engine.start()
    engine.close()
    assert action(home, aid)["status"] == "ESCALATED"
    assert target.restarts == 0
