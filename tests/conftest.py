import re
import shutil
import time

import pytest
from fastapi.testclient import TestClient

from phoenix.core import WEB, Home, audit, database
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
