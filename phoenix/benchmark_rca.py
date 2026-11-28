"""Compare local CPU diagnoses of one saved incident without changing the incident."""

import argparse
import json
import platform
import sqlite3
import threading
import time
from contextlib import closing
from pathlib import Path

import httpx

from .core import MODEL, default_state_directory, digest
from .investigation import ModelUnavailable, diagnose

MODELS = (MODEL, "qwen2.5-coder:3b")
OLLAMA = "http://127.0.0.1:11434"


def read_evidence(state_dir, incident):
    path = (state_dir / "phoenix.sqlite3").resolve()
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        row = db.execute(
            "SELECT revision, evidence FROM incidents WHERE id=?", (incident,)
        ).fetchone()
    if row is None:
        raise ValueError("Incident was not found in the local database")
    revision, raw = row
    evidence = json.loads(raw)
    if not isinstance(evidence, list) or not 1 <= len(evidence) <= 8:
        raise ValueError("Expected a bounded incident evidence packet")
    return revision, evidence


def server_process(psutil):
    for connection in psutil.net_connections(kind="tcp"):
        if (
            connection.status == psutil.CONN_LISTEN
            and connection.laddr.ip == "127.0.0.1"
            and connection.laddr.port == 11434
            and connection.pid
        ):
            return psutil.Process(connection.pid)
    raise ValueError("Cannot measure the Ollama listener on 127.0.0.1:11434")


def memory_sample(psutil, server):
    resident = 0
    for process in [server, *server.children(recursive=True)]:
        try:
            resident += process.memory_info().rss
        except psutil.NoSuchProcess:
            continue
    return resident / (1024**2), psutil.virtual_memory().available / (1024**3)


def measure(model, evidence, psutil, server):
    baseline, available = memory_sample(psutil, server)
    observations = [(baseline, available)]
    finished = threading.Event()

    def sample():
        while not finished.wait(0.25):
            try:
                observations.append(memory_sample(psutil, server))
            except psutil.Error:
                return

    sampler = threading.Thread(target=sample, daemon=True)
    sampler.start()
    start = time.monotonic()
    try:
        # A comparison releases each model after its request to fit the target laptop.
        diagnosis = diagnose(evidence, model, 0)
    finally:
        elapsed = time.monotonic() - start
        finished.set()
        sampler.join()
    return {
        "model": model,
        "elapsed_seconds": round(elapsed, 2),
        "initial_ollama_rss_mib": round(baseline, 1),
        "peak_sampled_ollama_rss_mib": round(max(rss for rss, _ in observations), 1),
        "minimum_available_system_gib": round(min(free for _, free in observations), 2),
        "memory_sample_count": len(observations),
        "unverified_hypothesis": diagnosis,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("incident", help="Local incident ID")
    parser.add_argument("--state-dir", type=Path, default=default_state_directory())
    parser.add_argument(
        "--model", choices=MODELS, action="append", help="Repeat to compare models in order"
    )
    args = parser.parse_args()
    try:
        import psutil
    except ImportError:
        parser.exit(2, 'Install the benchmark extra with pip install -e ".[benchmark]".\n')
    models = list(dict.fromkeys(args.model or [MODEL]))
    try:
        revision, evidence = read_evidence(args.state_dir, args.incident)
        with httpx.Client(base_url=OLLAMA, trust_env=False, timeout=5) as client:
            tags = client.get("/api/tags")
            tags.raise_for_status()
            installed = {row["name"]: row["digest"] for row in tags.json()["models"]}
            missing = [model for model in models if model not in installed]
            if missing:
                raise ValueError("Download the selected model first: " + ", ".join(missing))
            version = client.get("/api/version")
            version.raise_for_status()
            server = server_process(psutil)
            report = dict(
                incident=args.incident,
                revision=revision,
                evidence_sha256=digest(json.dumps(evidence, sort_keys=True)),
                ollama_version=version.json()["version"],
                cpu_only=True,
                system=platform.system(),
                physical_cpu_cores=psutil.cpu_count(logical=False),
                installed_ram_gib=round(psutil.virtual_memory().total / (1024**3), 2),
                runs=[],
            )
            for model in models:
                loaded = client.get("/api/ps")
                loaded.raise_for_status()
                warm = any(m["name"] == model for m in loaded.json()["models"])
                run = measure(model, evidence, psutil, server)
                report["runs"].append(
                    dict(**run, model_digest=installed[model], already_loaded=warm)
                )
        print(json.dumps(report, indent=2))
    except (
        OSError,
        sqlite3.Error,
        httpx.HTTPError,
        KeyError,
        ValueError,
        ModelUnavailable,
        psutil.Error,
    ) as exc:
        parser.exit(1, f"Benchmark incomplete. {exc}\n")


if __name__ == "__main__":
    main()
