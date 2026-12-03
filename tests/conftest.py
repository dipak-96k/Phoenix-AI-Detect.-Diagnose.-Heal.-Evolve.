import re
import secrets
import shutil
import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from phoenix.core import BASE, WEB, POLL, Home, audit, database
from phoenix.demo import create_demo
from phoenix.target import Target
from phoenix.web import create_app


@pytest.fixture(scope="session")
def initial(tmp_path_factory):
    home = Home(tmp_path_factory.mktemp("initial"))
    home.setup()
    return home


@pytest.fixture
def home(initial, tmp_path):
    root = tmp_path / "state"
    shutil.copytree(initial.root, root)
    return Home(root)


class FakeTarget:
    def __init__(self, home):
        self.home, self.restarts, self.count = home, 0, 10
        self.healthy, self.identity, self.metrics = True, True, True

    def authorize(self):
        from phoenix.target import TargetUnavailable

        if not self.identity:
            raise TargetUnavailable("Demo identity failed")
        return f"owned-instance-{self.restarts}"

    def restart(self):
        self.authorize()
        self.restarts += 1

    def observe(self):
        self.authorize()
        count = self.count if self.metrics else None
        return (
            int(self.healthy),
            count,
            0 if self.metrics else None,
            0,
            self.home.config()["revision"],
            self.authorize(),
        )

    def canary(self, missing_discount=False):
        self.count += 1
        return self.healthy


@pytest.fixture
def rig(home):
    target = FakeTarget(home)
    app = create_app(home, target, background=False)
    with TestClient(app, base_url=WEB, follow_redirects=False) as client:
        yield home, target, app.state.engine, client


def open_incident(home, kind="health_failure"):
    import uuid

    iid = uuid.uuid4().hex
    with database(home.db, True) as db:
        db.execute(
            "INSERT INTO incidents(id,kind,state,opened,revision,evidence) VALUES(?,?,'OPEN',?,?,'[]')",
            (iid, kind, time.time(), home.config()["revision"]),
        )
        audit(db, "detector", "incident_opened", iid)
    return iid


def login(home, client, role):
    assert (
        client.post(
            "/login", data={"key": home.login_key(role)}, headers={"Origin": WEB}
        ).status_code
        == 303
    )
    html = client.get("/").text
    return re.search('name="csrf" value="([^"]+)"', html)[1]


def post(client, path, csrf, **fields):
    return client.post(path, headers={"Origin": WEB}, data={"csrf": csrf, **fields})


def action(home, aid):
    with database(home.db) as db:
        return dict(db.execute("SELECT * FROM actions WHERE id=?", (aid,)).fetchone())


class RehearsalTarget(Target):
    """A new in-process payment app per start, using the production identity and HTTP routes."""

    def start(self):
        self.key = secrets.token_hex(32)
        self.client = TestClient(create_demo(self.home, self.key), base_url=BASE)
        self.client.__enter__()
        self.process = SimpleNamespace(poll=lambda: None)

    def stop(self):
        self.client.__exit__(None, None, None)
        self.process = None


@pytest.fixture
def rehearsal(home, monkeypatch):
    target = RehearsalTarget(home)
    target.client.close()
    target.start()
    app = create_app(home, target, background=False)
    engine = app.state.engine
    start = time.time()
    elapsed = 0

    def advance(seconds):
        nonlocal elapsed
        for _ in range(seconds):
            elapsed += 1
            if elapsed % POLL == 0:
                engine.tick()
        return False

    # Drive the regular worker and detector without sleeping through two 60-second windows.
    monkeypatch.setattr(time, "time", lambda: start + elapsed)
    monkeypatch.setattr(engine.stop, "wait", advance)
    monkeypatch.setattr(engine, "background", lambda fn, *args: fn(*args))
    try:
        with TestClient(app, base_url=WEB, follow_redirects=False) as client:
            engine.tick()
            yield client, advance
    finally:
        target.stop()
