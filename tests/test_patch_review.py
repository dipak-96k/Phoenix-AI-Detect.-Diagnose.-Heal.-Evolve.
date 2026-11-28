import json
import subprocess

import pytest
from conftest import action, login, open_incident

from phoenix import investigation as ai
from phoenix.core import STABLE, database
from phoenix.engine import Refused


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
