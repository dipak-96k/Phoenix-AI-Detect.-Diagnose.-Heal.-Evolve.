"""Fixed target, state storage and the isolated demo's local release history."""

import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import subprocess
import tempfile
import time
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

TARGET = "demo-payment"
BASE = "http://127.0.0.1:8001"
WEB = "http://127.0.0.1:8000"
MODEL = "qwen2.5-coder:1.5b"
TTL = 300
POLL = 5
WINDOW = 60
MIN_REQUESTS = 20
ERROR_RATE = 0.10
RECOVERY_ATTEMPTS = 2
RECOVERY_WINDOW = 60
ROOT = Path(__file__).resolve().parent
RULE = "payment_rule.py"
STABLE = (ROOT / "rules/stable.py").read_text(encoding="utf-8")
SEEDED = (ROOT / "rules/seeded.py").read_text(encoding="utf-8")


def default_state_directory():
    base = (
        os.environ.get("LOCALAPPDATA")
        or os.environ.get("XDG_STATE_HOME")
        or Path.home() / ".local/state"
    )
    return Path(base) / "PhoenixAI"


def stamp(ts):
    return datetime.fromtimestamp(ts, timezone.utc).isoformat(timespec="seconds")


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def proof(key, nonce):
    return hmac.new(key.encode(), nonce.encode(), hashlib.sha256).hexdigest()


@contextmanager
def database(path, write=False):
    db = sqlite3.connect(path, timeout=8, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    try:
        if write:
            db.execute("BEGIN IMMEDIATE")
        yield db
        db.commit()
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()


@dataclass(frozen=True)
class DetectionPolicy:
    min_requests: int = MIN_REQUESTS
    error_rate: float = ERROR_RATE

    def __post_init__(self):
        if type(self.min_requests) is not int or self.min_requests < 1:
            raise ValueError("Minimum requests per window must be a positive integer")
        if type(self.error_rate) not in (int, float) or not 0 < self.error_rate < 1:
            raise ValueError("Error-rate threshold must be between zero and one")


@dataclass(frozen=True)
class Home:
    root: Path

    @property
    def db(self):
        return self.root / "phoenix.sqlite3"

    @property
    def demo(self):
        return self.root / "payments.sqlite3"

    @property
    def repo(self):
        path = self.root / "payment-history.git"
        if path.resolve() != self.root.resolve() / path.name:
            raise ValueError("Demo history must reside in the authorized state directory")
        return path

    @property
    def logs(self):
        return self.root / "payments.jsonl"

    def detection_policy(self):
        with database(self.db) as db:
            row = db.execute("SELECT value FROM settings WHERE name='detection_policy'").fetchone()
        return DetectionPolicy(**json.loads(row[0])) if row else DetectionPolicy()

    def setup(self, policy: DetectionPolicy | None = None):
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        with database(self.db) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)
        with database(self.db, True) as db:
            registered = db.execute("SELECT value FROM settings WHERE name='target'").fetchone()
            initial_policy = DetectionPolicy() if registered or policy is None else policy
            db.execute(
                "INSERT OR IGNORE INTO settings VALUES('detection_policy',?)",
                (json.dumps(asdict(initial_policy)),),
            )
            if policy is not None:
                saved = db.execute(
                    "SELECT value FROM settings WHERE name='detection_policy'"
                ).fetchone()
                if DetectionPolicy(**json.loads(saved[0])) != policy:
                    raise ValueError(
                        "Detector settings can only be chosen for a new demo directory"
                    )
            for role in ("viewer", "operator", "approver"):
                db.execute(
                    "INSERT OR IGNORE INTO settings VALUES(?,?)",
                    ("key_" + role, secrets.token_urlsafe(32)),
                )
            db.execute("INSERT OR IGNORE INTO settings VALUES('target',?)", (BASE,))
            if db.execute("SELECT value FROM settings WHERE name='target'").fetchone()[0] != BASE:
                raise RuntimeError("Configured target differs from the authorized demo")
            if not self.repo.exists():
                self.git("init", "--bare", str(self.repo), outside=True)
            stable = self._release("stable", STABLE)
            seeded = self._release("seeded", SEEDED, stable)
        with database(self.demo) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(
                """
            CREATE TABLE IF NOT EXISTS config(id INTEGER PRIMARY KEY CHECK(id=1),
                revision TEXT NOT NULL, limit_cents INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS payments(id TEXT PRIMARY KEY, cents INTEGER,
                paid INTEGER, request_id TEXT, created REAL);
            """
            )
            db.execute("INSERT OR IGNORE INTO config VALUES(1,?,10000)", (seeded,))

    def git(self, *args, data=None, outside=False):
        cmd = ["git", "-c", "core.autocrlf=false", "-c", "core.hooksPath=" + os.devnull]
        if os.name == "nt":
            cmd += ["-c", "core.longpaths=true"]
        if not outside:
            # Some Git for Windows commands also limit the length of GIT_DIR itself.
            cmd += ["-C", str(self.repo), "--git-dir=."]
        env = dict(
            {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")},
            GIT_CONFIG_NOSYSTEM="1",
            GIT_CONFIG_GLOBAL=os.devnull,
            GIT_TERMINAL_PROMPT="0",
            GIT_AUTHOR_NAME="Phoenix Demo",
            GIT_AUTHOR_EMAIL="demo@localhost",
            GIT_COMMITTER_NAME="Phoenix Demo",
            GIT_COMMITTER_EMAIL="demo@localhost",
        )
        result = subprocess.run(
            [*cmd, *args],
            input=(data or "").encode("utf-8"),
            capture_output=True,
            timeout=15,
            check=True,
            env=env,
        )
        return result.stdout.decode("utf-8").strip()

    def commit_rule(self, source, parent=None):
        blob = self.git("hash-object", "-w", "--stdin", data=source)
        tree = self.git("mktree", data=f"100644 blob {blob}\t{RULE}\n")
        parents = ["-p", parent] if parent else []
        return self.git("commit-tree", tree, *parents, data="Simulated payment release\n")

    def _release(self, name, code, parent=None):
        ref = f"refs/heads/{name}"
        try:
            revision = self.git("rev-parse", "--verify", ref)
        except subprocess.CalledProcessError:
            revision = self.commit_rule(code, parent)
            self.git("update-ref", ref, revision)
        if self.source(revision) != code:
            raise RuntimeError("Demo release integrity check failed")
        return revision

    def source(self, revision):
        self.check_revision(revision)
        return self.git("show", f"{revision}^{{commit}}:{RULE}") + "\n"

    @staticmethod
    def check_revision(revision):
        if not isinstance(revision, str) or not re.fullmatch(
            r"(?:[a-f0-9]{40}|[a-f0-9]{64})", revision
        ):
            raise ValueError("A full local commit ID is required")

    @contextmanager
    def checkout(self, revision):
        self.check_revision(revision)
        with tempfile.TemporaryDirectory(dir=self.root, prefix="verify-") as temp:
            work = Path(temp).resolve() / "checkout"
            assert work.is_relative_to(self.root.resolve())
            if os.name == "nt":
                # A linked worktree passes its absolute admin path to a child Git process.
                # A private local clone can use a short, relative .git even in a deep directory.
                self.git(
                    "clone", "--local", "--no-hardlinks", "--no-checkout",
                    str(self.repo.resolve()), str(work), outside=True,
                )
                self.git(
                    "-C", str(work), "--git-dir=.git", "--work-tree=.", "checkout",
                    "--detach", f"{revision}^{{commit}}", outside=True,
                )
                yield work
                return
            self.git("worktree", "add", "--detach", str(work), f"{revision}^{{commit}}")
            try:
                yield work
            finally:
                self.git("worktree", "remove", "--force", str(work))

    def config(self):
        with database(self.demo) as db:
            return dict(db.execute("SELECT revision,limit_cents FROM config WHERE id=1").fetchone())

    def login_key(self, role="approver"):
        with database(self.db) as db:
            return db.execute(
                "SELECT value FROM settings WHERE name=?", ("key_" + role,)
            ).fetchone()[0]


SCHEMA = """
CREATE TABLE IF NOT EXISTS settings(name TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS incidents(
    id TEXT PRIMARY KEY, kind TEXT, state TEXT, opened REAL, resolved REAL,
    revision TEXT, evidence TEXT, diagnosis TEXT, investigation_seconds REAL,
    detected_seconds REAL, verification TEXT, good INTEGER DEFAULT 0);
CREATE UNIQUE INDEX IF NOT EXISTS active_incident ON incidents(kind)
    WHERE state NOT IN ('RESOLVED','ESCALATED');
CREATE TABLE IF NOT EXISTS proposals(incident TEXT PRIMARY KEY REFERENCES incidents(id), base TEXT,
    source_hash TEXT, diff TEXT, model TEXT, created REAL);
CREATE TABLE IF NOT EXISTS actions(
    id TEXT PRIMARY KEY, incident TEXT REFERENCES incidents(id), target TEXT NOT NULL,
    operation TEXT NOT NULL, payload TEXT NOT NULL, fingerprint TEXT NOT NULL,
    status TEXT NOT NULL, created REAL NOT NULL, expires REAL NOT NULL,
    decided_by TEXT, completed REAL);
CREATE UNIQUE INDEX IF NOT EXISTS one_pending ON actions(incident)
    WHERE status IN ('PENDING','EXECUTING','VERIFYING');
CREATE TABLE IF NOT EXISTS recovery_expectations(
    action TEXT PRIMARY KEY REFERENCES actions(id), instance TEXT NOT NULL,
    revision TEXT NOT NULL, limit_cents INTEGER);
CREATE TABLE IF NOT EXISTS audit(seq INTEGER PRIMARY KEY, at REAL NOT NULL,
    actor TEXT NOT NULL, event TEXT NOT NULL, incident TEXT, action TEXT, detail TEXT);
CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit
    BEGIN SELECT RAISE(ABORT,'append only'); END;
CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit
    BEGIN SELECT RAISE(ABORT,'append only'); END;
CREATE INDEX IF NOT EXISTS incident_audit_event ON audit(incident,event,seq);
CREATE TABLE IF NOT EXISTS samples(at REAL PRIMARY KEY, health INTEGER,
    requests REAL, errors REAL, seconds REAL, revision TEXT, instance TEXT);
"""


def audit(db, actor, event, incident=None, action=None, detail=""):
    db.execute(
        "INSERT INTO audit(at,actor,event,incident,action,detail) VALUES(?,?,?,?,?,?)",
        (time.time(), actor, event, incident, action, detail),
    )


def recovery_attempts(db, iid):
    # A regression after resolution opens a fresh episode on the same incident.
    return db.execute(
        "SELECT count(*) FROM audit WHERE incident=? AND event='execution_started' "
        "AND seq>COALESCE((SELECT max(seq) FROM audit WHERE incident=? "
        "AND event='regression_reopened'),0)",
        (iid, iid),
    ).fetchone()[0]


def event_digest(action, incident, operation, payload, expires):
    return "v2-" + digest(
        json.dumps(
            [action, incident, TARGET, BASE, operation, payload, "local-approver", expires],
            sort_keys=True,
            separators=(",", ":"),
        )
    )
