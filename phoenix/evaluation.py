"""Export real telemetry windows and compare optional CPU anomaly scoring offline."""

import argparse
import csv
import hashlib
import json
import math
import sys
from collections import deque
from pathlib import Path

from .core import POLL, WINDOW, Home, database, stamp
from .engine import fault_condition

FEATURES = (
    "requests_per_s",
    "error_fraction",
    "mean_latency_s",
    "failed_health",
    "missing_metrics",
)
FIELDS = ("at", "scenario", "label", "rule", *FEATURES)


def windows(home):
    policy = home.detection_policy()
    with database(home.db) as db:
        samples = db.execute("SELECT * FROM samples ORDER BY at").fetchall()
        exercises = db.execute(
            "SELECT at,detail FROM audit WHERE event='demo_fault_started' ORDER BY at"
        ).fetchall()
    history = deque()
    boundary = samples[0]["at"] + WINDOW if samples else 0
    for s in samples:
        now = s["at"]
        history.append(s)
        while history[0]["at"] < now - 2 * WINDOW - 2 * POLL:
            history.popleft()
        if now < boundary:
            continue
        boundary = now + WINDOW
        window = [r for r in history if r["at"] >= now - WINDOW - POLL]
        if len(window) < 2 or any(
            b["at"] - a["at"] > 2.5 * POLL for a, b in zip(window, window[1:])
        ):
            continue
        a, b = window[0], window[-1]
        missing = any(r["requests"] is None for r in window) or a["instance"] != b["instance"]
        count = 0 if missing else max(0, b["requests"] - a["requests"])
        errors = 0 if missing else max(0, b["errors"] - a["errors"])
        latency = 0 if missing else max(0, b["seconds"] - a["seconds"])
        scenario = next((e["detail"] for e in reversed(exercises) if 0 <= now - e["at"] <= 150), "")
        rule = int(fault_condition(list(history), now, policy=policy)[0] is not None)
        features = (
            count / max(b["at"] - a["at"], 1),
            errors / max(count, 1),
            latency / max(count, 1),
            int(any(r["health"] == 0 for r in window)),
            int(missing),
        )
        yield dict(
            at=stamp(now), scenario=scenario, label="", rule=rule, **dict(zip(FEATURES, features))
        )


def scorecard(truth, pred):
    tp = sum(a == b == 1 for a, b in zip(truth, pred))
    fp = sum(a == 0 and b == 1 for a, b in zip(truth, pred))
    fn = sum(a == 1 and b == 0 for a, b in zip(truth, pred))
    precision = tp / max(tp + fp, 1)
    recall = tp / max(tp + fn, 1)
    return dict(
        precision=precision,
        recall=recall,
        f1=2 * precision * recall / (precision + recall) if tp else 0,
        false_alert_windows=fp,
    )


def evaluate(rows):
    import sklearn
    from sklearn.ensemble import IsolationForest

    if len(rows) < 30 or any(r["label"] not in ("0", "1") for r in rows):
        raise ValueError(
            "Supply at least 30 reviewed windows, each labeled 0 (normal) or 1 (fault)"
        )
    rows = sorted(rows, key=lambda r: r["at"])
    if len({r["at"] for r in rows}) != len(rows):
        raise ValueError("Duplicate telemetry timestamps")
    train_end, val_end = int(len(rows) * 0.6), int(len(rows) * 0.8)
    matrix = [[float(r[k]) for k in FEATURES] for r in rows]
    if any(not math.isfinite(x) for features in matrix for x in features):
        raise ValueError("Non-finite telemetry feature")
    labels = [int(r["label"]) for r in rows]
    normal = [x for x, label in zip(matrix[:train_end], labels[:train_end]) if label == 0]
    if (
        len(normal) < 10
        or set(labels[train_end:val_end]) != {0, 1}
        or set(labels[val_end:]) != {0, 1}
    ):
        raise ValueError(
            "Need ten normal training windows and both labels in validation and test periods"
        )
    # The validation block selects the threshold. Neither model fitting nor threshold choice sees test data.
    model = IsolationForest(n_estimators=64, random_state=42, n_jobs=1).fit(normal)
    valid = -model.score_samples(matrix[train_end:val_end])
    threshold = max(
        sorted(set(valid)),
        key=lambda t: scorecard(labels[train_end:val_end], [int(x >= t) for x in valid])["f1"],
    )
    scores = -model.score_samples(matrix[val_end:])
    truth = labels[val_end:]
    version = hashlib.sha256(
        json.dumps([sklearn.__version__, normal, float(threshold)]).encode()
    ).hexdigest()[:12]
    return dict(
        model="IsolationForest",
        version=version,
        split=[train_end, val_end - train_end, len(truth)],
        threshold=float(threshold),
        rule=scorecard(truth, [int(r["rule"]) for r in rows[val_end:]]),
        ml=scorecard(truth, [int(x >= threshold) for x in scores]),
        held_out=[
            dict(at=r["at"], score=float(x), label=int(r["label"]), model_version=version)
            for r, x in zip(rows[val_end:], scores)
        ],
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["export", "evaluate"])
    parser.add_argument(
        "path", type=Path, help="State directory for export, or reviewed CSV for evaluation"
    )
    args = parser.parse_args()
    if args.command == "export":
        home = Home(args.path.resolve())
        if not home.db.is_file():
            parser.error("Phoenix state directory does not contain a monitoring database")
        writer = csv.DictWriter(sys.stdout, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(windows(home))
    else:
        with args.path.open(encoding="utf-8-sig", newline="") as data:
            try:
                print(json.dumps(evaluate(list(csv.DictReader(data))), indent=2))
            except (ValueError, KeyError) as exc:
                parser.error(str(exc))


if __name__ == "__main__":
    main()
