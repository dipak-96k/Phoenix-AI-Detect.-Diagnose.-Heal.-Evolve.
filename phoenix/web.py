"""Local dashboard. Mutations use same-origin forms, role checks and CSRF tokens."""

import csv
import io
import json
import secrets
import time
from contextlib import asynccontextmanager
from urllib.parse import parse_qs

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from jinja2 import Environment, FileSystemLoader, select_autoescape
from starlette.concurrency import run_in_threadpool
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.responses import HTMLResponse

from .core import (
    BASE,
    MODEL,
    POLL,
    RECOVERY_ATTEMPTS,
    ROOT,
    TARGET,
    WEB,
    audit,
    database,
    recovery_attempts,
    stamp,
)
from .engine import Engine, Refused
from .investigation import pricing_hypothesis
from .target import Target, TargetUnavailable


def observation_summary(event):
    if event["event"] == "health_observation":
        try:
            data = json.loads(event["detail"])
        except (ValueError, TypeError):
            return None
        if isinstance(data, dict) and "healthy_intervals" in data:
            payment = "passed" if data.get("canary_passed") else "failed"
            return f"{data['healthy_intervals']} of 3 healthy intervals · test payment {payment}"
    return None


def create_app(home, target=None, *, background=True):
    target = target or Target(home)
    engine = Engine(home, target)
    sessions = {}
    templates = Environment(
        loader=FileSystemLoader(ROOT / "templates"), autoescape=select_autoescape()
    )
    templates.filters["stamp"] = stamp
    templates.globals["observation_summary"] = observation_summary
    templates.filters["pretty"] = lambda s: json.dumps(json.loads(s), indent=2, ensure_ascii=False)

    @asynccontextmanager
    async def lifespan(app):
        if background:
            try:
                await run_in_threadpool(target.start)
                engine.start()
                yield
            finally:
                await run_in_threadpool(engine.close)
                await run_in_threadpool(target.close)
        else:
            yield

    app = FastAPI(title="Phoenix AI", lifespan=lifespan, docs_url=None, redoc_url=None)
    app.state.engine = engine
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1"])
    app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")

    def page(name, **kw):
        return HTMLResponse(
            templates.get_template(name).render(base=BASE, target=TARGET, model=MODEL, **kw)
        )

    def check(request, role="viewer"):
        sid = request.cookies.get("phoenix_session", "")
        session = sessions.get(sid)
        if not session or session["expires"] <= time.time():
            raise HTTPException(401, "Sign in to the dashboard")
        if {"viewer": 0, "operator": 1, "approver": 2}[session["role"]] < {
            "viewer": 0,
            "operator": 1,
            "approver": 2,
        }[role]:
            raise HTTPException(403, "This operation requires the " + role + " role")
        return session

    async def form(request, role=None):
        if request.headers.get("origin") != WEB or request.headers.get("host") != "127.0.0.1:8000":
            raise HTTPException(403, "Open the dashboard at its registered loopback address")
        if (
            request.headers.get("content-type", "").split(";")[0]
            != "application/x-www-form-urlencoded"
        ):
            raise HTTPException(400, "Use the dashboard form")
        body = bytearray()
        async for chunk in request.stream():
            body.extend(chunk)
            if len(body) > 4096:
                raise HTTPException(400, "Form exceeds limit")
        try:
            f = {
                k: v[0]
                for k, v in parse_qs(body.decode(), strict_parsing=True, max_num_fields=6).items()
                if len(v) == 1
            }
        except (ValueError, UnicodeError):
            raise HTTPException(400, "Invalid form")
        if role and not secrets.compare_digest(
            f.get("csrf", "").encode(), check(request, role)["csrf"].encode()
        ):
            raise HTTPException(403, "Form token expired")
        return f

    @app.middleware("http")
    async def response_headers(request, call_next):
        response = await call_next(request)
        if request.method == "POST" and response.status_code >= 400:
            with database(home.db, True) as db:
                path = request.url.path.split("/")
                # Only generated IDs and catalog route names enter the audit log.
                action = (
                    path[2]
                    if len(path) == 4 and path[1] == "actions" and valid_id(path[2])
                    else None
                )
                owner = sessions.get(request.cookies.get("phoenix_session", ""), {}).get(
                    "role", "anonymous"
                )
                incident = db.execute(
                    "SELECT incident FROM actions WHERE id=?", (action,)
                ).fetchone()
                if len(path) == 4 and path[1] == "incidents" and valid_id(path[2]):
                    incident = db.execute(
                        "SELECT id FROM incidents WHERE id=?", (path[2],)
                    ).fetchone()
                audit(
                    db,
                    owner,
                    "request_denied",
                    incident[0] if incident else None,
                    action,
                    detail=f"HTTP {response.status_code}"
                    + getattr(request.state, "audit_reason", ""),
                )
        response.headers.update(
            {
                "Cache-Control": "no-store",
                "X-Frame-Options": "DENY",
                "X-Content-Type-Options": "nosniff",
                "Referrer-Policy": "same-origin",
                "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'; "
                "object-src 'none'; base-uri 'none'; form-action 'self'",
            }
        )
        return response

    @app.exception_handler(Refused)
    async def refused(request, exc):
        request.state.audit_reason = " · " + str(exc)
        return page_error(str(exc), 409)

    @app.exception_handler(TargetUnavailable)
    async def unavailable(request, exc):
        request.state.audit_reason = " · " + str(exc)
        return page_error(str(exc), 409)

    def page_error(message, status):
        response = page("error.html", message=message)
        response.status_code = status
        return response

    def valid_id(value):
        return len(value) == 32 and all(c in "0123456789abcdef" for c in value)

    @app.get("/login")
    def login_page(request: Request):
        try:
            check(request)
        except HTTPException:
            return page("login.html")
        return RedirectResponse("/", 303)

    @app.post("/login")
    async def login(request: Request):
        f = await form(request)
        role = None
        for candidate in ("viewer", "operator", "approver"):
            if secrets.compare_digest(
                f.get("key", "").encode(), home.login_key(candidate).encode()
            ):
                role = candidate
        if role is None:
            response = page(
                "login.html",
                error="That key was not recognized. Copy the key from the project terminal and try again.",
            )
            response.status_code = 403
            return response
        now = time.time()
        for old in [k for k, s in sessions.items() if s["expires"] <= now]:
            sessions.pop(old, None)
        sid = secrets.token_urlsafe(32)
        sessions[sid] = dict(role=role, csrf=secrets.token_urlsafe(24), expires=now + 8 * 3600)
        response = RedirectResponse("/", 303)
        response.set_cookie(
            "phoenix_session", sid, httponly=True, samesite="strict", max_age=8 * 3600
        )
        with database(home.db, True) as db:
            audit(db, role, "signed_in")
        return response

    @app.post("/logout")
    async def logout(request: Request):
        await form(request, "viewer")
        sessions.pop(request.cookies.get("phoenix_session"), None)
        response = RedirectResponse("/", 303)
        response.delete_cookie("phoenix_session")
        return response

    def present_incident(row):
        return dict(**dict(row), severity="MEDIUM" if row["kind"] == "telemetry_stale" else "HIGH")

    def snapshot(state=""):
        with database(home.db) as db:
            db.execute("BEGIN")
            s = db.execute("SELECT * FROM samples ORDER BY at DESC LIMIT 1").fetchone()
            last_scrape = db.execute(
                "SELECT max(at) FROM samples WHERE requests IS NOT NULL"
            ).fetchone()[0]
            states = [
                r[0] for r in db.execute("SELECT DISTINCT state FROM incidents ORDER BY state")
            ]
            rows = db.execute(
                "SELECT * FROM incidents WHERE (?='' OR state=?) ORDER BY opened DESC LIMIT 100",
                (state, state),
            ).fetchall()
            counts = db.execute(
                "SELECT count(*) AS total, sum(state='AWAITING_APPROVAL') AS pending,"
                "sum(state NOT IN ('RESOLVED','ESCALATED')) AS active FROM incidents"
            ).fetchone()
        fresh = (
            s is not None and s["requests"] is not None and 0 <= time.time() - s["at"] <= 2.5 * POLL
        )
        status = ("HEALTHY" if s["health"] else "UNHEALTHY") if fresh else "UNKNOWN"
        return dict(
            sample=dict(s) if s else None,
            health=status,
            freshness="FRESH" if fresh else "UNKNOWN",
            last_scrape=last_scrape,
            poll_seconds=POLL,
            incidents=[present_incident(r) for r in rows],
            states=states,
            selected_state=state,
            counts=counts,
        )

    def detail(iid):
        with database(home.db) as db:
            db.execute("BEGIN")
            r = db.execute("SELECT * FROM incidents WHERE id=?", (iid,)).fetchone()
            if not r:
                raise HTTPException(404, "Incident not found")
            actions = db.execute(
                "SELECT * FROM actions WHERE incident=? ORDER BY created DESC,rowid DESC", (iid,)
            ).fetchall()
            events = db.execute(
                "SELECT * FROM audit WHERE incident=? ORDER BY seq", (iid,)
            ).fetchall()
            proposal = db.execute(
                "SELECT * FROM proposals WHERE incident=? AND base=?", (iid, r["revision"])
            ).fetchone()
            attempts = recovery_attempts(db, iid)
        observed = json.loads(r["evidence"])
        rule_hypothesis = pricing_hypothesis(observed)
        return dict(
            incident=present_incident(r),
            rule_hypothesis=rule_hypothesis.model_dump() if rule_hypothesis else None,
            actions=[dict(a) for a in actions],
            events=[dict(e) for e in events],
            proposal=dict(proposal) if proposal else None,
            recovery_budget={"used": attempts, "limit": RECOVERY_ATTEMPTS},
        )

    def postmortem_data(iid):
        data = detail(iid)
        r = data["incident"]
        return dict(
            incident=iid,
            target=TARGET,
            signal=r["kind"],
            severity=r["severity"],
            status=r["state"],
            opened=r["opened"],
            resolved=r["resolved"],
            revision=r["revision"],
            observed=json.loads(r["evidence"]),
            unverified_hypothesis=json.loads(r["diagnosis"] or "null"),
            unverified_rule_hypothesis=data["rule_hypothesis"],
            proposed_patch=data["proposal"],
            patch_test_evidence=json.loads(r["verification"] or "null"),
            timeline=data["events"],
            actions=data["actions"],
            recovery_budget=data["recovery_budget"],
        )

    @app.get("/")
    def dashboard(request: Request, state: str = ""):
        try:
            session = check(request)
        except HTTPException:
            return page("login.html")
        return page("index.html", session=session, **snapshot(state))

    @app.get("/incidents/{iid}")
    def incident(iid: str, request: Request):
        session = check(request)
        data = detail(iid)
        r = data["incident"]
        return page(
            "incident.html",
            session=session,
            verification=json.loads(r["verification"] or "null"),
            evidence=json.loads(r["evidence"]),
            diagnosis=json.loads(r["diagnosis"] or "null"),
            **data,
        )

    @app.get("/audit")
    def audit_view(request: Request):
        session = check(request)
        with database(home.db) as db:
            events = db.execute("SELECT * FROM audit ORDER BY seq DESC LIMIT 250").fetchall()
        return page("audit.html", session=session, events=events)

    @app.post("/lab")
    async def lab(request: Request):
        f = await form(request, "operator")
        await run_in_threadpool(
            engine.lab, f.get("scenario", ""), actor=check(request, "operator")["role"]
        )
        return RedirectResponse("/", 303)

    @app.post("/incidents/{iid}/investigate")
    async def investigate(iid: str, request: Request):
        f = await form(request, "operator")
        await run_in_threadpool(
            engine.investigate,
            iid,
            f.get("task", "diagnose"),
            actor=check(request, "operator")["role"],
        )
        return RedirectResponse("/incidents/" + iid, 303)

    @app.post("/incidents/{iid}/propose")
    async def propose(iid: str, request: Request):
        f = await form(request, "operator")
        limit = (
            int(f["limit"])
            if f.get("limit", "").isascii() and f.get("limit", "").isdigit()
            else None
        )
        await run_in_threadpool(
            engine.propose_action,
            iid,
            f.get("operation", ""),
            limit,
            actor=check(request, "operator")["role"],
        )
        return RedirectResponse("/incidents/" + iid, 303)

    @app.post("/actions/{aid}/{decision}")
    async def decision(aid: str, decision: str, request: Request):
        f = await form(request, "approver")
        if decision not in {"approve", "reject"}:
            raise HTTPException(404)
        await run_in_threadpool(engine.decide, aid, f.get("fingerprint", ""), decision == "approve")
        with database(home.db) as db:
            iid = db.execute("SELECT incident FROM actions WHERE id=?", (aid,)).fetchone()[0]
        return RedirectResponse("/incidents/" + iid, 303)

    @app.get("/api/incidents")
    def incidents(request: Request, state: str = ""):
        check(request)
        return snapshot(state)["incidents"]

    @app.get("/api/apps")
    def applications(request: Request):
        check(request)
        return [
            dict(
                id=TARGET,
                environment="demo",
                endpoint=BASE,
                health_url=BASE + "/health",
                metrics_url=BASE + "/metrics",
            )
        ]

    @app.get("/api/apps/demo-payment/health")
    def app_health(request: Request):
        check(request)
        data = snapshot()
        return dict(
            target=TARGET,
            endpoint=BASE,
            status=data["health"],
            sample=data["sample"],
            freshness=data["freshness"],
            last_successful_scrape=data["last_scrape"],
            min_requests_per_window=engine.detection_policy.min_requests,
            error_rate_threshold=engine.detection_policy.error_rate,
        )

    @app.get("/api/incidents/{iid}")
    def incident_json(iid: str, request: Request):
        check(request)
        return detail(iid)

    @app.get("/api/reports/{iid}")
    def report(iid: str, request: Request):
        check(request)
        return JSONResponse(
            postmortem_data(iid),
            headers={"Content-Disposition": "attachment; filename=incident-report.json"},
        )

    @app.get("/incidents/{iid}/postmortem.txt")
    def download_postmortem(iid: str, request: Request):
        check(request)
        report = postmortem_data(iid)
        body = templates.get_template("postmortem.txt").render(**report)
        return PlainTextResponse(
            body,
            headers={
                "Content-Disposition": f'attachment; filename="phoenix-{iid[:8]}-postmortem.txt"'
            },
        )

    @app.get("/api/benchmarks.csv")
    def benchmarks(request: Request):
        check(request)
        with database(home.db) as db:
            rows = db.execute(
                "SELECT id,kind,state,detected_seconds,CASE WHEN diagnosis IS NOT NULL THEN investigation_seconds END,"
                "resolved-opened AS lifetime_recovery_s,"
                "resolved-COALESCE((SELECT at FROM audit WHERE incident=i.id AND "
                "event='regression_reopened' ORDER BY seq DESC LIMIT 1),opened) AS recovery_s,"
                "verification FROM incidents i ORDER BY opened"
            ).fetchall()
        out = io.StringIO()
        writer = csv.writer(out)
        writer.writerow(
            [
                "incident",
                "scenario",
                "state",
                "detection_after_maturity_s",
                "investigation_s",
                "time_to_recover_from_detection_s",
                "post_patch_test_exit",
                "pre_patch_test_exit",
                "pre_patch_tests",
                "post_patch_tests",
                "episode_time_to_recover_s",
            ]
        )
        for r in rows:
            v = json.loads(r["verification"] or "null")
            before, after = (v["before"], v["after"]) if v else ({}, {})
            writer.writerow(
                [
                    *list(r)[:6],
                    after.get("exit_code"),
                    before.get("exit_code"),
                    before.get("tests"),
                    after.get("tests"),
                    r["recovery_s"],
                ]
            )
        return Response(
            out.getvalue(),
            media_type="text/csv",
            headers={"Content-Disposition": "attachment; filename=phoenix-benchmarks.csv"},
        )

    return app
