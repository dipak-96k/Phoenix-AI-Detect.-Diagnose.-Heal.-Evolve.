"""A localhost-only FastAPI service that records simulated payments in SQLite."""

import json
import logging
import secrets
import time
from contextlib import asynccontextmanager
from functools import lru_cache
from logging.handlers import RotatingFileHandler
from typing import Literal

from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import JSONResponse, Response
from prometheus_client import CollectorRegistry, Counter, Histogram, generate_latest
from pydantic import BaseModel, ConfigDict, Field, model_validator
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .core import SEEDED, STABLE, TARGET, Home, database, proof, stamp
from .rules import seeded, stable


class Payment(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    amount_cents: int = Field(gt=0, le=100000)
    discount_cents: int | None = Field(default=0, ge=0)

    @model_validator(mode="after")
    def valid_discount(self):
        if (self.discount_cents or 0) > self.amount_cents:
            raise ValueError("Discount exceeds the simulated transaction")
        return self


Scenario = Literal["payment_error", "unhealthy", "metrics_paused", "missing_discount"]


def create_demo(home: Home, key: str):
    @asynccontextmanager
    async def lifespan(app):
        try:
            yield
        finally:
            handler.close()

    app = FastAPI(title="Simulated Payment Service", lifespan=lifespan)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1"])
    registry = CollectorRegistry()
    requests = Counter("payment_requests", "Simulated payment attempts", registry=registry)
    errors = Counter("payment_errors", "Simulated server errors", registry=registry)
    latency = Histogram("payment_latency_seconds", "Simulated payment duration", registry=registry)
    instance = secrets.token_hex(12)
    until = {"unhealthy": 0.0, "metrics_paused": 0.0, "payment_error": 0.0}
    log = logging.Logger("payment")
    handler = RotatingFileHandler(home.logs, maxBytes=512000, backupCount=2, encoding="utf-8")
    log.addHandler(handler)

    @lru_cache(maxsize=2)
    def load_rule(revision):
        code = home.source(revision)
        if code == STABLE:
            return stable.payable
        if code == SEEDED:
            return seeded.payable
        raise RuntimeError("Unauthorized payment rule")

    def pay(data, *, canary=False):
        started = time.perf_counter()
        request = secrets.token_hex(12)
        config = home.config()
        code, result, status = "OK", {}, 200
        requests.inc()
        try:
            if time.monotonic() < until["payment_error"]:
                code, status = "DEMO_FORCED_ERROR", 500
            elif data.amount_cents > config["limit_cents"]:
                code, status = "DEMO_LIMIT", 422
            else:
                amount = load_rule(config["revision"])(data.amount_cents, data.discount_cents)
                if canary:
                    result = {"amount_cents": amount}
                else:
                    txn = "sim_" + secrets.token_hex(8)
                    with database(home.demo, True) as db:
                        db.execute(
                            "INSERT INTO payments VALUES(?,?,?,?,?)",
                            (txn, data.amount_cents, amount, request, time.time()),
                        )
                        db.execute(
                            "DELETE FROM payments WHERE rowid <= "
                            "(SELECT max(rowid)-5000 FROM payments)"
                        )
                    result = {"transaction_id": txn, "amount_cents": amount, "simulated": True}
        except TypeError:
            code, status = "DISCOUNT_TYPE_ERROR", 500
        finally:
            latency.observe(time.perf_counter() - started)
        if status >= 500:
            errors.inc()
        log.info(
            json.dumps(
                dict(
                    at=stamp(time.time()),
                    service=TARGET,
                    request_id=request,
                    code=code,
                    status=status,
                    revision=config["revision"],
                )
            )
        )
        return JSONResponse(dict(result, request_id=request, outcome=code), status)

    @app.post("/payments")
    def payments(data: Payment):
        return pay(data)

    @app.get("/health")
    def health():
        ok = time.monotonic() >= until["unhealthy"]
        return JSONResponse(
            {
                "service": TARGET,
                "status": "HEALTHY" if ok else "UNHEALTHY",
                "revision": home.config()["revision"],
            },
            200 if ok else 503,
        )

    @app.get("/metrics")
    def metrics():
        if time.monotonic() < until["metrics_paused"]:
            raise HTTPException(503, "Demo metrics paused")
        return Response(generate_latest(registry), media_type="text/plain; version=0.0.4")

    @app.get("/identity")
    def identity(nonce: str):
        if len(nonce) != 32:
            raise HTTPException(400, "Invalid challenge")
        return {"service": TARGET, "proof": proof(key, nonce), "instance": instance}

    def authorize(token):
        if not secrets.compare_digest(token or "", key):
            raise HTTPException(403, "Demo operator required")

    @app.post("/test/canary")
    def canary(missing_discount: bool = False, x_demo_key: str = Header(default="")):
        authorize(x_demo_key)
        return pay(
            Payment(amount_cents=100, discount_cents=None if missing_discount else 0), canary=True
        )

    @app.post("/test/faults/{scenario}")
    def fault(scenario: Scenario, x_demo_key: str = Header(default="")):
        authorize(x_demo_key)
        if scenario == "missing_discount":
            return pay(Payment(amount_cents=100, discount_cents=None))
        until[scenario] = time.monotonic() + 150
        return {"scenario": scenario, "expires_in_seconds": 150}

    return app
