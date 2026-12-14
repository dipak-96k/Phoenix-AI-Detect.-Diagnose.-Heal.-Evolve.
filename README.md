# Phoenix AI

Phoenix monitors one simulated FastAPI payment service at `127.0.0.1:8001`. It records telemetry and incidents in SQLite, collects evidence, and lets a human review and authorize recovery from the local dashboard. The demo uses dummy amounts in cents and has no payment gateway. Its core runs on CPU with Python, Git and SQLite. No cloud account, API key or subscription is needed to run it.

The Windows CPU release includes the installable wheel, all eight acceptance results, measured timings and known limitations. [Phoenix AI 0.1.0 build 2](releases/0.1.0-build.2/README.md)

## Run on Windows or Linux

Use Python 3.11 or later and Git on your path. From the repository, create an environment and install the project. These Windows commands also install the test tools.

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -e ".[test]"
.\.venv\Scripts\python -m phoenix run
```

On Linux use `.venv/bin/python` in the last two commands. Leave the server terminal open. In a second terminal, retrieve the local approver key with the same Python environment.

```powershell
.\.venv\Scripts\python -m phoenix key
```

Open [the dashboard](http://127.0.0.1:8000) and enter the key. Use `key --role viewer` or `key --role operator` for a lower-privilege session. Keys are private to the OS account. The approver can also perform operator tasks. Use **Sign out** to switch roles. The payment service exposes [health](http://127.0.0.1:8001/health), [metrics](http://127.0.0.1:8001/metrics) and its [FastAPI interface](http://127.0.0.1:8001/docs).

The controller starts its own payment process and verifies its identity on the fixed address. Both services bind only to loopback. Keep ports 8000 and 8001 available. Ctrl+C in the server terminal stops the controller and its child. Restarting the controller preserves local history. The default state directory is `%LOCALAPPDATA%\PhoenixAI` on Windows and `$XDG_STATE_HOME/PhoenixAI` or `~/.local/state/PhoenixAI` on Linux. For a disposable exercise, supply a new directory to both commands, for example `python -m phoenix run .phoenix` and `python -m phoenix key .phoenix`. Use a private, unsynced directory for persistent work.

## Walk through an incident

1. Submit a dummy transaction using the FastAPI interface or the command below. The response includes a simulated transaction ID, the amount and a request ID that appears in the local JSON log.
2. In the dashboard, run **Unhealthy service**. Refresh after two five-second checks. Open the incident and inspect its evidence.
3. Select **Restart payment service** and **Request approval**. Inspect the incident, named target, exact operation, revision and expiry. Try **Reject** first. The process keeps running and the rejection appears in the audit trail.
4. To exercise an actual recovery, request a new action, review it and choose **Approve and execute** yourself. Each decision is single-use and expires five minutes after the proposal. Refresh to see health verification. Three consecutive healthy traffic intervals are required. A failed observation window escalates the incident.
5. Download the incident report and benchmark CSV. Evidence, unverified hypotheses, patch test results and recovery decisions are separate fields.

```powershell
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8001/payments -ContentType application/json -Body '{"amount_cents":500,"discount_cents":50}'
```

## Detection and diagnostic exercises

| Dashboard exercise | Expected result |
| --- | --- |
| Unhealthy service | Two consecutive failed health checks open a health incident. A managed restart clears the transient fault. |
| Paused metrics | Two missing scrapes open a telemetry incident. Freshness shows `UNKNOWN`. |
| Payment error spike | Bounded synthetic traffic drives the 5xx rate above 10% over two consecutive 60-second windows with at least 20 requests per window. Repeated detections share one incident. |
| Missing discount | A dummy payment with an explicit null discount reproduces an ordinary pricing defect in the seeded release. The incident links the error to its request IDs and Git revision. The stable release handles the same input. |

The native monitor reads the payment metrics every five seconds. Lack of fresh samples results in `UNKNOWN`. The monitor retains one day of samples, rotates JSON logs, and keeps incident evidence and append-only audit records in SQLite.

On first startup in a new state directory, `python -m phoenix run .phoenix --min-requests 20 --error-rate 0.10` sets the minimum requests and 5xx fraction per detection window. The example uses the release defaults. Phoenix saves them in SQLite and displays them in the authenticated health API. Existing directories retain their commissioning values. Recovery verification uses its own fixed health policy.

### Check the demo with standalone Prometheus (optional)

With the demo running and `prometheus.exe` on your PATH, run this from the repository in PowerShell. The collector listens on loopback and scrapes `demo-payment` every 15 seconds. [Scrape configuration](ops/prometheus.yml)

```powershell
prometheus.exe --config.file=ops/prometheus.yml --web.listen-address=127.0.0.1:9090 --storage.tsdb.retention.time=1d "--storage.tsdb.path=$env:LOCALAPPDATA\PhoenixAI-Prometheus"
```

Open [Prometheus Targets](http://127.0.0.1:9090/targets) and check that `demo-payment` is `UP`. Query `payment_requests_total{job="demo-payment"}`, send one dummy payment using the example above, then repeat the query after the next scrape.

To run the automated acceptance check with disposable payment data, use a free port 8001 and set `PHOENIX_PROMETHEUS` to your server executable. The test starts and stops its own payment child and collector.

```powershell
$env:PHOENIX_PROMETHEUS = (Get-Command prometheus.exe).Source
try {
    .\.venv\Scripts\python -m pytest tests/test_prometheus_scrape.py -s
} finally {
    Remove-Item Env:\PHOENIX_PROMETHEUS
}
```

## Local AI and patch verification

The missing-discount incident can also be investigated offline. When both a matching error log and the seeded Git rule are present, the incident view and JSON report include a rule-based hypothesis, its two evidence references and a suggested regression test. The observed log omits the request value, so the proposed cause stays unverified.

For local model inference, install [Ollama](https://ollama.com/) and pull `qwen2.5-coder:1.5b`. With its server on `127.0.0.1:11434`, use **Investigate with Ollama** in an incident. Phoenix sends a bounded evidence packet with approved fields, validates the response schema and evidence IDs, and labels the result unverified. One job runs at a time. The optional `ai` dependency group adds LangGraph and local SQLite checkpoints. Monitoring continues during model outages.

To measure inference on your own PC, install the `benchmark` extra and run `python -m phoenix.benchmark_rca INCIDENT_ID` in the project environment. It reads the saved evidence and prints a CPU-only run report with the model digest, elapsed time, cited hypothesis, sampled peak memory for the Ollama process tree and minimum available system RAM. Add `--model qwen2.5-coder:1.5b --model qwen2.5-coder:3b` to compare both installed variants sequentially with the same input. The benchmark releases each model after its request.

The [Windows benchmark](docs/phase-4-cpu-benchmark.json) recorded 15.56 seconds and 1,179 MiB peak Ollama memory with the default 1.5B model. The 3B model used 2,100 MiB and proposed a cause that the demo contradicted. Phoenix validates that citations exist and keeps model diagnoses labeled as unverified.

For a missing-discount incident, choose **Generate patch** and inspect the diff. For **Run isolated tests**, fetch the test image once using the command for your setup.

| Local engine | Image setup |
| --- | --- |
| Docker CLI on Windows with a local Linux container engine, or Docker on Linux | `docker pull python:3.13-alpine` |
| Windows with no native Docker CLI and Docker Engine installed in the WSL2 distribution named `PhoenixDocker` | `wsl -d PhoenixDocker --cd / --exec docker pull python:3.13-alpine` |

Phoenix uses the local engine socket. It opens a disposable Git worktree at the incident revision, checks the permitted one-file change with Git, and tests both versions using the same local image ID. The original rule must fail only the null-discount case. The candidate must pass it and both existing pricing cases.

Each test runs as UID 65534 with a read-only root, cleared environment, no network access, no host directory mounts and a 25-second timeout. The test program checks those process and network restrictions and the effective limits of 128 MiB RAM, half a CPU and 32 processes before loading the pricing rule. The dashboard records the results and hashes. If a repeat verification fails, the prior result stays in the audit trail and the candidate requires a successful run before it becomes eligible for approval again.

The first verified patch fixed a null discount in a simulated 250-cent payment. The original rule passed two of three tests. The proposed rule passed all three. [Recorded Phase 5 verification](docs/phase-5-patch-verification.json)

## Review a recovery in Phase 6

Sign in as the local approver. For the saved missing-discount incident, open the proposed diff and its isolated test results. Choose **Apply verified payment patch**, then **Request approval**. For a restart demonstration, open a health-failure incident and choose **Restart payment service**.

1. Review the operation, target, revision and expiry. Choose **Reject** for the first request. The timeline records the rejection and the execution count stays at zero.
2. Request the operation again. Review the new five-minute request. If you authorize this exact change, choose **Approve and execute**. Refresh the incident to follow the health observations.
3. Phoenix tests a 100-cent payment and checks traffic on the expected service instance and revision. Resolution requires three consecutive healthy intervals spanning at least 15 seconds, with new requests and at most 10% errors in each interval. Persistent failure escalates at the 60-second verification deadline. The JSON report includes the observations and the roles that requested and decided the action.

Each incident episode permits two execution attempts. A retry needs a fresh request, a fresh dashboard approval and the 15-second recovery cooldown. Rejected and expired requests leave both attempts available if nothing has executed. A regression after resolution opens a new episode. Pending requests created by older versions expire on startup and can be requested again.

**Approved code changes in this version** promote only the verified fix for the demo pricing rule. The reviewable artifact includes its diff, hash, base revision and test results. Rollback selects a known-good demo Git release. The supported configuration change is the simulated transaction limit (100 to 100,000 cents). All four operations use the same dashboard approval policy. The controller validates the owned child, target, incident and exact payload immediately before execution. It consumes the decision before running the operation and escalates interrupted executions. It cannot accept a shell command, arbitrary path, external URL or release from the model.

## Phase 7 dashboard and postmortems

The overview polls every five seconds while its tab is visible. **Last successful scrape** shows the most recent retained sample with payment counters. A missed scrape or an overdue collector changes freshness to **UNKNOWN**. The last poll can be newer than the last successful scrape.

Open an incident to follow its evidence references, review the proposed diff and isolated test results, and inspect recovery decisions in chronological order in the timeline. **Download postmortem** saves a plain-text report with observed evidence, unverified explanations, patch checks and recorded recovery actions. **Export JSON** provides the same incident data for processing. Viewers can use both downloads.

The automated rehearsal used temporary payment apps, SQLite and Git. Its four scenarios and outcomes are recorded in the [rehearsal evidence](docs/phase-7/scenarios.json). To repeat the detector and dashboard checks, run `python -m pytest tests/test_dashboard_rehearsal.py`. Setting `PHOENIX_VERIFY_DEMO=1` also exercises the local Ollama and Docker patch workflow.

Follow the unhealthy-service exercise from detection through rejection, a fresh approval, and verified recovery in the [dashboard recording](docs/phase-7/restart-walkthrough.webm). The viewer downloaded the [sample postmortem](docs/phase-7/sample-postmortem.txt) at the end of that run. See the [overview](docs/phase-7/overview.png), [evidence references](docs/phase-7/evidence.png), [approval request](docs/phase-7/approval.png) and [verified pricing patch](docs/phase-7/verified-patch.png).

To record a fresh rehearsal, use a development environment with Python Playwright, its FFmpeg helper, Microsoft Edge, local Ollama and the Docker test image. Set `PHOENIX_MEDIA_DIR` to a new output directory and run `python -m pytest tests/record_dashboard.py`. The browser uses isolated test sessions and temporary payment data.

## Tests

To evaluate optional anomaly scoring, install the `ml` dependency group. Run `python -m phoenix.evaluation export STATE_DIRECTORY` to export observed windows as CSV. Review the timestamps against the fault exercises and fill in each label with 0 for normal or 1 for a fault. Run `python -m phoenix.evaluation evaluate reviewed.csv` to compare deterministic rules and Isolation Forest on chronological 60/20/20 splits. The report includes per-window scores, model version, precision, recall, F1 and false alerts. Live recovery decisions always use deterministic policy.

```powershell
.\.venv\Scripts\python -m pytest
```

The opt-in live check starts both processes on the real loopback ports with disposable state. It makes a healthy payment, injects a missing-discount fault, waits for the detection windows, reads the report and rejects a proposed restart in the dashboard flow. Stop any existing demo before running it.

```powershell
$env:PHOENIX_LIVE_TEST = "1"
.\.venv\Scripts\python -m pytest tests/test_live_demo.py -s
Remove-Item Env:\PHOENIX_LIVE_TEST
```

## Release validation on a CPU laptop

The dashboard and policy worker share one FastAPI process on port 8000. A separate FastAPI process serves dummy transactions on port 8001. The controller checks the child's identity before collecting telemetry or executing an approved action. Phoenix stores incidents, decisions and audit events in SQLite. It sends a bounded evidence packet to local Ollama and runs candidate pricing tests in two short-lived, offline Linux containers. Only the dashboard approver can authorize promotion of a verified change to the demo.

For the complete verification run on Windows, use a local Ollama server with `qwen2.5-coder:1.5b` installed and a running Linux Docker engine with `python:3.13-alpine` already downloaded. This laptop uses the `PhoenixDocker` WSL2 distribution. The native Docker CLI is also supported. The following commands run the real-clock benchmark using disposable data and a test approver. Your running dashboard can stay open.

```powershell
.\.venv\Scripts\python -m pip install -e ".[test,ai,ml,benchmark]"
$env:PHOENIX_VERIFY_DEMO = "1"
$env:PHOENIX_RELEASE_BENCH = "1"
try {
    .\.venv\Scripts\python -m pytest -o junit_family=legacy --junitxml=.pytest_cache/release.xml
} finally {
    Remove-Item Env:\PHOENIX_VERIFY_DEMO, Env:\PHOENIX_RELEASE_BENCH
}
```

The release record maps every SRS requirement and acceptance case to evidence. It includes measured CPU timings, memory use, a CSV from a resolved incident and the remaining owner walkthrough. [Phase 8 release record](docs/phase-8/validation.md) · [Implementation plan](docs/implementation-plan.md) · [Apache License 2.0](LICENSE)
