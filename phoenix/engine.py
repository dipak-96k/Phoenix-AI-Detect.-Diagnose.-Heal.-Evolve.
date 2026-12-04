"""Deterministic monitoring and single-use approval policy for one demo target."""

import json
import threading
import time
from uuid import uuid4

import httpx

from . import investigation as ai
from .core import (
    BASE,
    ERROR_RATE,
    DetectionPolicy,
    MODEL,
    POLL,
    RECOVERY_ATTEMPTS,
    RECOVERY_WINDOW,
    SEEDED,
    STABLE,
    TARGET,
    TTL,
    WINDOW,
    audit,
    database,
    digest,
    event_digest,
    recovery_attempts,
)
from .target import TargetUnavailable
from .workflow import run_model

FAULTS = {"payment_error", "missing_discount", "metrics_paused", "unhealthy"}


class Refused(ValueError):
    pass


def fault_condition(rows, now, window=WINDOW, policy=DetectionPolicy()):
    if not rows or now - rows[-1]["at"] > 2 * POLL:
        return "telemetry_stale", None
    if len(rows) < 2:
        return None, None
    last = rows[-2:]
    if all(r["requests"] is None for r in last):
        return "telemetry_stale", last[0]["at"]
    if all(r["health"] == 0 for r in last):
        return "health_failure", last[0]["at"]
    # Use three counter readings around two consecutive, non-overlapping windows.
    start = next((r for r in reversed(rows) if r["at"] <= now - 2 * window), None)
    if start is None or now - 2 * window - start["at"] > 2 * POLL:
        return None, None
    readings = [r for r in rows if r["at"] >= start["at"]]
    if any(r["requests"] is None or r["instance"] != start["instance"] for r in readings):
        return None, None
    if any(b["at"] - a["at"] > 2.5 * POLL for a, b in zip(readings, readings[1:])):
        return None, None
    mid = max((r for r in readings if r["at"] <= now - window), key=lambda r: r["at"])
    for a, b in [(start, mid), (mid, readings[-1])]:
        count = b["requests"] - a["requests"]
        if count < policy.min_requests or (b["errors"] - a["errors"]) / count <= policy.error_rate:
            return None, None
    return "payment_errors", start["at"] + 2 * window


class Engine:
    def __init__(self, home, target):
        self.home, self.target = home, target
        self.detection_policy = home.detection_policy()
        self.stop = threading.Event()
        self.worker = None
        self.jobs = set()
        self.jobs_lock = threading.Lock()
        self.model_lock = threading.Lock()
        self.action_lock = threading.RLock()
        self.lab_lock = threading.Lock()

    def start(self):
        with database(self.home.db, True) as db:
            self.expire(db, time.time())
            running = db.execute(
                "SELECT * FROM actions WHERE status IN ('EXECUTING','VERIFYING')"
            ).fetchall()
            for action in running:
                self._finish(
                    db, action, False, "Controller interrupted; check the target before retrying"
                )
            for row in db.execute(
                "SELECT id FROM incidents WHERE state IN ('INVESTIGATING','TESTING')"
            ).fetchall():
                db.execute("UPDATE incidents SET state='OPEN' WHERE id=?", (row["id"],))
                audit(db, "worker", "investigation_interrupted", row["id"])
        self.worker = threading.Thread(target=self._run, daemon=True)
        self.worker.start()

    def close(self):
        self.stop.set()
        if self.worker:
            self.worker.join(5)
        with self.jobs_lock:
            pending = list(self.jobs)
        for job in pending:
            job.join(2)

    def _run(self):
        while not self.stop.is_set():
            try:
                self.tick()
            except Exception as exc:
                with database(self.home.db, True) as db:
                    audit(db, "worker", "monitor_error", detail=type(exc).__name__)
            self.stop.wait(POLL)

    def background(self, fn, *args):
        def wrapper():
            try:
                fn(*args)
            finally:
                with self.jobs_lock:
                    self.jobs.discard(threading.current_thread())

        thread = threading.Thread(target=wrapper, daemon=True)
        with self.jobs_lock:
            self.jobs.add(thread)
        thread.start()

    def tick(self):
        # The same lock prevents sampling halfway through a release switch.
        with self.action_lock:
            self._tick()

    def _tick(self):
        with database(self.home.db) as db:
            verifying = db.execute(
                "SELECT a.*,i.evidence,x.instance AS expected_instance,x.revision AS expected_revision,"
                "x.limit_cents AS expected_limit FROM actions a JOIN incidents i ON a.incident=i.id "
                "LEFT JOIN recovery_expectations x ON x.action=a.id "
                "WHERE a.status='VERIFYING'"
            ).fetchall()
        try:
            needs_discount = any(
                e.get("code") == "DISCOUNT_TYPE_ERROR"
                for action in verifying
                for e in json.loads(action["evidence"])
            )
            canary = self.target.canary(needs_discount) if verifying else False
            values = self.target.observe()
        except (httpx.HTTPError, KeyError, ValueError, TargetUnavailable):
            values, canary = (None, None, None, None, None, None), False
        now = time.time()
        with database(self.home.db, True) as db:
            db.execute("INSERT INTO samples VALUES(?,?,?,?,?,?,?)", (now, *values))
            db.execute("DELETE FROM samples WHERE at<?", (now - 86400,))
            self.expire(db, now)
            rows = db.execute(
                "SELECT * FROM samples WHERE at>=? ORDER BY at", (now - 2 * WINDOW - 2 * POLL,)
            ).fetchall()
            kind, mature = fault_condition(rows, now, policy=self.detection_policy)
            if kind:
                active = db.execute(
                    "SELECT id,state,resolved FROM incidents WHERE kind=? ORDER BY opened DESC LIMIT 1",
                    (kind,),
                ).fetchone()
                regression = active is not None and active["state"] == "RESOLVED"
                if regression:
                    fresh = [r for r in rows if r["at"] > active["resolved"]]
                    regression = (
                        fault_condition(fresh, now, policy=self.detection_policy)[0] == kind
                    )
                if active is None or regression:
                    revision = values[4] or self.home.config()["revision"]
                    evidence = ai.collect(self.home, kind, (now, *values[:4], revision, values[5]))
                    if regression and now - active["resolved"] <= 300:
                        db.execute(
                            "UPDATE incidents SET state='REOPENED',resolved=NULL,revision=?,evidence=?,"
                            "diagnosis=NULL,investigation_seconds=NULL,verification=NULL,good=0 WHERE id=?",
                            (revision, json.dumps(evidence), active["id"]),
                        )
                        audit(db, "detector", "regression_reopened", active["id"], detail=kind)
                    else:
                        new_id = uuid4().hex
                        db.execute(
                            "INSERT INTO incidents(id,kind,state,opened,revision,evidence,detected_seconds) "
                            "VALUES(?,?,'OPEN',?,?,?,?)",
                            (
                                new_id,
                                kind,
                                now,
                                revision,
                                json.dumps(evidence),
                                max(0, now - (mature or now)),
                            ),
                        )
                        audit(db, "detector", "incident_opened", new_id, detail=kind)
            for action in verifying:
                self._verify_health(db, action, rows, canary, now)

    def expire(self, db, now):
        for row in db.execute(
            "SELECT * FROM actions WHERE status='PENDING' AND (expires<=? OR fingerprint NOT LIKE 'v2-%')",
            (now,),
        ).fetchall():
            db.execute("UPDATE actions SET status='EXPIRED' WHERE id=?", (row["id"],))
            db.execute(
                "UPDATE incidents SET state=CASE WHEN verification IS NOT NULL THEN "
                "'VERIFIED_CANDIDATE' ELSE 'OPEN' END WHERE id=?",
                (row["incident"],),
            )
            reason = (
                "Review period elapsed"
                if row["expires"] <= now
                else "Fresh approval binding required"
            )
            audit(db, "policy", "approval_expired", row["incident"], row["id"], reason)

    def _verify_health(self, db, action, rows, canary, now):
        recent = [r for r in rows if r["at"] >= action["completed"]]
        elapsed = now - action["completed"]
        observations = {"canary_passed": canary}
        good = False
        if len(recent) >= 2:
            a, b = recent[-2:]
            observations.update(
                healthy=a["health"] == b["health"] == 1,
                same_instance=bool(action["expected_instance"])
                and a["instance"] == b["instance"] == action["expected_instance"],
                same_revision=bool(action["expected_revision"])
                and a["revision"] == b["revision"] == action["expected_revision"],
                timely=0 < b["at"] - a["at"] <= 2.5 * POLL,
            )
            if action["expected_limit"] is not None:
                observations["limit_matches"] = (
                    self.home.config()["limit_cents"] == action["expected_limit"]
                )
            checks_pass = all(observations.values())
            if all(r[k] is not None for r in (a, b) for k in ("requests", "errors")):
                count = b["requests"] - a["requests"]
                errors = b["errors"] - a["errors"]
                observations.update(requests=count, errors=errors)
                good = checks_pass and count > 0 and 0 <= errors / count <= ERROR_RATE
        iid = action["incident"]
        db.execute(
            "UPDATE incidents SET good=CASE WHEN ? THEN good+1 ELSE 0 END WHERE id=?", (good, iid)
        )
        streak = db.execute("SELECT good FROM incidents WHERE id=?", (iid,)).fetchone()[0]
        observations["healthy_intervals"] = streak
        observations["elapsed_seconds"] = round(elapsed, 2)
        audit(db, "worker", "health_observation", iid, action["id"], json.dumps(observations))
        if (
            elapsed <= RECOVERY_WINDOW
            and streak >= 3
            and len(recent) >= 4
            and now - recent[-4]["at"] >= 3 * POLL
        ):
            self._finish(db, action, True, "Three consecutive healthy traffic intervals")
        elif elapsed >= RECOVERY_WINDOW:
            self._finish(db, action, False, "Sustained recovery was not observed within 60 seconds")

    def _finish(self, db, row, ok, message):
        now = time.time()
        db.execute(
            "UPDATE actions SET status=?,completed=? WHERE id=?",
            ("SUCCEEDED" if ok else "ESCALATED", now, row["id"]),
        )
        db.execute(
            "UPDATE incidents SET state=?,resolved=? WHERE id=?",
            ("RESOLVED" if ok else "ESCALATED", now if ok else None, row["incident"]),
        )
        audit(
            db,
            "worker",
            "recovery_verified" if ok else "recovery_escalated",
            row["incident"],
            row["id"],
            message,
        )

    def _payload(self, incident, operation, limit):
        config = self.home.config()
        payload = {"endpoint": BASE, "revision": config["revision"]}
        if operation == "rollback":
            payload["to_revision"] = self.home.git("rev-parse", "--verify", "refs/heads/stable")
        elif operation == "set_limit":
            if type(limit) is not int or not 100 <= limit <= 100000:
                raise Refused("Simulated transaction limit must be 100–100000 cents")
            payload.update(previous_limit=config["limit_cents"], limit_cents=limit)
        elif operation == "apply_patch":
            try:
                verified = json.loads(incident["verification"] or "null")
            except (ValueError, TypeError) as exc:
                raise Refused("Invalid stored patch verification") from exc
            expected_diff = ai.change_diff(SEEDED, STABLE)
            if (
                not isinstance(verified, dict)
                or verified.get("base") != config["revision"]
                or verified["base"] != incident["revision"]
                or verified.get("source_hash") != digest(STABLE)
                or verified.get("diff") != expected_diff
                or verified.get("diff_hash") != digest(expected_diff)
            ):
                raise Refused("A sandbox-verified candidate for the active revision is required")
            payload["diff_hash"] = verified["diff_hash"]
        elif operation != "restart":
            raise Refused("Operation is outside the recovery catalog")
        return payload

    @staticmethod
    def check_attempt_budget(db, iid):
        if recovery_attempts(db, iid) >= RECOVERY_ATTEMPTS:
            raise Refused("Recovery attempt limit reached for this incident episode")

    def propose_action(self, iid, operation, limit=None, *, actor="operator"):
        if actor not in {"operator", "approver"}:
            raise Refused("Recovery proposals require a local operator or approver")
        with self.action_lock, database(self.home.db, True) as db:
            self.expire(db, time.time())
            row = db.execute("SELECT * FROM incidents WHERE id=?", (iid,)).fetchone()
            if not row or row["state"] not in {
                "OPEN",
                "REOPENED",
                "HYPOTHESIS_READY",
                "PATCH_PROPOSED",
                "VERIFIED_CANDIDATE",
                "REJECTED",
                "ESCALATED",
            }:
                raise Refused("Incident cannot accept a new recovery proposal")
            self.check_attempt_budget(db, iid)
            payload = self._payload(row, operation, limit)
            aid, now = uuid4().hex, time.time()
            expires = now + TTL
            fp = event_digest(aid, iid, operation, payload, expires)
            db.execute(
                "INSERT INTO actions VALUES(?,?,?,?,?,?,'PENDING',?,?,NULL,NULL)",
                (
                    aid,
                    iid,
                    TARGET,
                    operation,
                    json.dumps(payload, sort_keys=True),
                    fp,
                    now,
                    expires,
                ),
            )
            db.execute("UPDATE incidents SET state='AWAITING_APPROVAL',good=0 WHERE id=?", (iid,))
            audit(
                db,
                "local-" + actor,
                "action_proposed",
                iid,
                aid,
                json.dumps(payload, sort_keys=True),
            )
            return aid

    def decide(self, aid, fingerprint, approve):
        with self.action_lock:
            self._decide(aid, fingerprint, approve)

    def _decide(self, aid, fingerprint, approve):
        now = time.time()
        with database(self.home.db, True) as db:
            self.expire(db, now)
        with database(self.home.db, True) as db:
            row = db.execute("SELECT * FROM actions WHERE id=?", (aid,)).fetchone()
            if not row or row["status"] != "PENDING":
                raise Refused("Decision expired, already used, or unknown")
            iid, op = row["incident"], row["operation"]
            incident = db.execute("SELECT * FROM incidents WHERE id=?", (iid,)).fetchone()
            try:
                payload = json.loads(row["payload"])
            except (ValueError, TypeError) as exc:
                raise Refused("Invalid stored approval payload") from exc
            if (
                not isinstance(payload, dict)
                or row["target"] != TARGET
                or incident["state"] != "AWAITING_APPROVAL"
                or row["fingerprint"] != fingerprint
                or event_digest(aid, iid, op, payload, row["expires"]) != fingerprint
            ):
                raise Refused(
                    "Approval binding differs from the recorded incident, target or action"
                )
            if not approve:
                db.execute(
                    "UPDATE actions SET status='REJECTED',decided_by='local-approver',completed=? WHERE id=?",
                    (now, aid),
                )
                db.execute("UPDATE incidents SET state='REJECTED' WHERE id=?", (iid,))
                audit(db, "local-approver", "rejected", iid, aid, fingerprint)
                return
            self.check_attempt_budget(db, iid)
            if db.execute(
                "SELECT 1 FROM actions WHERE status IN ('VERIFYING','EXECUTING')"
            ).fetchone():
                raise Refused("Another recovery is active")
            if db.execute(
                "SELECT 1 FROM actions WHERE completed>? AND status IN ('SUCCEEDED','ESCALATED')",
                (now - 15,),
            ).fetchone():
                raise Refused("Target is in its recovery cooldown")
            approved_instance = self.target.authorize()
            if (
                self._payload(incident, op, payload.get("limit_cents")) != payload
                or time.time() >= row["expires"]
            ):
                raise Refused("Target configuration changed or the approval window elapsed")
            db.execute(
                "UPDATE actions SET status='EXECUTING',decided_by='local-approver' WHERE id=?",
                (aid,),
            )
            db.execute("UPDATE incidents SET state='RECOVERING' WHERE id=?", (iid,))
            audit(db, "local-approver", "approved", iid, aid, fingerprint)
            audit(db, "controller", "execution_started", iid, aid, op)
        try:
            instance, revision = self._execute_approved(
                op, payload, approved_instance, row["expires"]
            )
        except Exception as exc:
            with database(self.home.db, True) as db:
                reason = (
                    str(exc)
                    if isinstance(exc, (Refused, TargetUnavailable))
                    else type(exc).__name__
                )
                self._finish(db, row, False, reason)
            raise Refused("Recovery stopped and escalated; see the audit trail") from exc
        with database(self.home.db, True) as db:
            db.execute(
                "INSERT INTO recovery_expectations(action,instance,revision,limit_cents) VALUES(?,?,?,?)",
                (aid, instance, revision, payload.get("limit_cents")),
            )
            db.execute(
                "UPDATE actions SET status='VERIFYING',completed=? WHERE id=?", (time.time(), aid)
            )
            db.execute("UPDATE incidents SET state='VERIFYING_HEALTH',good=0 WHERE id=?", (iid,))
            audit(
                db,
                "controller",
                "execution_completed",
                iid,
                aid,
                json.dumps(
                    {
                        "instance": instance,
                        "revision": revision,
                        "limit_cents": payload.get("limit_cents"),
                    }
                ),
            )

    def _execute_approved(self, op, payload, approved_instance, expires):
        def validate_target():
            if self.target.authorize() != approved_instance or time.time() >= expires:
                raise Refused("Target changed or approval expired before execution")

        revision = payload["revision"]
        if op == "restart":
            if self.home.config()["revision"] != revision:
                raise Refused("Revision changed before restart")
            validate_target()
            self.target.restart()
            instance = self.target.authorize()
            if instance == approved_instance:
                raise Refused("The restarted payment instance could not be confirmed")
            return instance, revision

        with database(self.home.demo, True) as demo:
            current = demo.execute("SELECT * FROM config WHERE id=1").fetchone()
            if current["revision"] != revision:
                raise Refused("Revision changed before execution")
            validate_target()
            if op == "set_limit":
                if current["limit_cents"] != payload["previous_limit"]:
                    raise Refused("Limit changed before execution")
                demo.execute(
                    "UPDATE config SET limit_cents=? WHERE id=1", (payload["limit_cents"],)
                )
            elif op in {"apply_patch", "rollback"}:
                revision = (
                    self.home.commit_rule(STABLE, revision)
                    if op == "apply_patch"
                    else payload["to_revision"]
                )
                if self.home.source(revision) != STABLE:
                    raise Refused("Release content failed the policy check")
                validate_target()
                demo.execute("UPDATE config SET revision=? WHERE id=1", (revision,))
            else:
                raise Refused("Unknown recovery operation")
        return approved_instance, revision

    def investigate(self, iid, task="diagnose", *, actor="operator"):
        if task not in {"diagnose", "propose", "verify"}:
            raise Refused("Unknown investigation task")
        if not self.model_lock.acquire(blocking=False):
            raise Refused("A local investigation is already running")
        try:
            with database(self.home.db, True) as db:
                row = db.execute("SELECT * FROM incidents WHERE id=?", (iid,)).fetchone()
                if not row or row["state"] not in {
                    "OPEN",
                    "REOPENED",
                    "HYPOTHESIS_READY",
                    "PATCH_PROPOSED",
                    "REJECTED",
                    "VERIFIED_CANDIDATE",
                }:
                    raise Refused("Incident is outside an investigable state")
                if task == "verify":
                    if row["verification"]:
                        audit(
                            db, "worker", "previous_verification", iid, detail=row["verification"]
                        )
                    db.execute(
                        "UPDATE incidents SET state='TESTING',verification=NULL WHERE id=?", (iid,)
                    )
                else:
                    db.execute("UPDATE incidents SET state='INVESTIGATING' WHERE id=?", (iid,))
                event = {
                    "verify": "verification_requested",
                    "propose": "patch_requested",
                    "diagnose": "investigation_requested",
                }[task]
                audit(db, actor, event, iid)
            self.background(self._investigate, dict(row), task)
        except BaseException:
            self.model_lock.release()
            raise

    def _investigate(self, row, task):
        iid, started = row["id"], time.monotonic()
        failure_state = (
            "PATCH_PROPOSED" if task == "verify" and row["verification"] else row["state"]
        )
        try:
            evidence = json.loads(row["evidence"])
            if task in {"propose", "verify"}:
                if not any(e.get("code") == "DISCOUNT_TYPE_ERROR" for e in evidence):
                    raise Refused("The incident has no evidence of the seeded pricing defect")
                source = self.home.source(row["revision"])
                if source != SEEDED:
                    raise Refused("The seeded pricing defect is absent at this revision")
                with database(self.home.db) as db:
                    prior = db.execute(
                        "SELECT * FROM proposals WHERE incident=? AND base=?",
                        (iid, row["revision"]),
                    ).fetchone()
                if prior is None:
                    replacement = self._model_run(iid, evidence, "propose")
                    with database(self.home.db, True) as db:
                        db.execute(
                            "INSERT OR REPLACE INTO proposals VALUES(?,?,?,?,?,?)",
                            (
                                iid,
                                row["revision"],
                                digest(replacement),
                                ai.change_diff(source, replacement),
                                MODEL,
                                time.time(),
                            ),
                        )
                        audit(db, "worker", "patch_proposed", iid, detail="Reviewable diff stored")
                elif prior["source_hash"] != digest(STABLE) or prior["diff"] != ai.change_diff(
                    source, STABLE
                ):
                    raise Refused("Stored patch no longer matches the allowed change")
                failure_state = "PATCH_PROPOSED"
                if task == "propose":
                    with database(self.home.db, True) as db:
                        db.execute("UPDATE incidents SET state='PATCH_PROPOSED' WHERE id=?", (iid,))
                    return
                result = ai.verify(self.home, row["revision"], STABLE)
            else:
                result = self._model_run(iid, evidence, "diagnose")
            with database(self.home.db, True) as db:
                if task == "verify":
                    db.execute(
                        "UPDATE incidents SET verification=?,state='VERIFIED_CANDIDATE' WHERE id=?",
                        (json.dumps(result), iid),
                    )
                else:
                    db.execute(
                        "UPDATE incidents SET diagnosis=?,state='HYPOTHESIS_READY',investigation_seconds=? WHERE id=?",
                        (json.dumps(result), time.monotonic() - started, iid),
                    )
                audit(
                    db,
                    "worker",
                    "candidate_verified" if task == "verify" else "unverified_hypothesis_recorded",
                    iid,
                )
        except Exception as exc:
            # Never persist raw external model output, shell output or HTTP credentials.
            with database(self.home.db, True) as db:
                db.execute("UPDATE incidents SET state=? WHERE id=?", (failure_state, iid))
                detail = (
                    "Local model unavailable"
                    if isinstance(exc, ai.ModelUnavailable)
                    else type(exc).__name__
                )
                if type(exc) is RuntimeError and str(exc) in {
                    "Docker unavailable; candidate has no sandbox verification",
                    "Local python:3.13-alpine sandbox image unavailable",
                    "Sandbox could not start",
                    "Sandbox isolation checks did not pass",
                }:
                    detail = str(exc)
                audit(db, "worker", task + "_incomplete", iid, detail=detail)
        finally:
            self.model_lock.release()

    def _model_run(self, iid, evidence, task):
        started = time.monotonic()
        outcome = "failed"
        try:
            result = run_model(self.home, iid, evidence, task)
            outcome = "completed"
            return result
        finally:
            detail = dict(
                task=task,
                model=MODEL,
                outcome=outcome,
                elapsed_s=round(time.monotonic() - started, 3),
            )
            with database(self.home.db, True) as db:
                audit(db, "worker", "local_model_run", iid, detail=json.dumps(detail))

    def lab(self, scenario, *, actor="operator"):
        if scenario not in FAULTS or not self.lab_lock.acquire(blocking=False):
            raise Refused("Unknown scenario or another exercise is running")
        try:
            self.target.simulate(scenario)
            with database(self.home.db, True) as db:
                audit(db, actor, "demo_fault_started", detail=scenario)
            self.background(self._traffic, scenario)
        except BaseException:
            self.lab_lock.release()
            raise

    def _traffic(self, scenario):
        try:
            if scenario in {"payment_error", "missing_discount"}:
                for _ in range(145):
                    if self.stop.wait(1):
                        break
                    if scenario == "missing_discount":
                        self.target.simulate(scenario)
                    else:
                        self.target.canary()
        except (TargetUnavailable, httpx.HTTPError):
            pass
        finally:
            self.lab_lock.release()
