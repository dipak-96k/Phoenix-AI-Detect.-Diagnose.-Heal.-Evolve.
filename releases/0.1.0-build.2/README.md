# Phoenix AI 0.1.0 build 2

Windows CPU release for the local, simulated payment demo. The dashboard listens on `127.0.0.1:8000` and its managed FastAPI payment service listens on `127.0.0.1:8001`. Both use the local machine. No payment gateway or hosted inference service is involved.

[Download the wheel](phoenix_ai_demo-0.1.0-2-py3-none-any.whl?raw=true) · [SHA-256](SHA256SUMS) · [Test results](results.json) · [Benchmark CSV](benchmarks.csv) · [Walkthrough recording](restart-walkthrough.webm?raw=true) · [Sample postmortem](sample-postmortem.txt)

## Acceptance on 14 December 2026

All eight SRS acceptance cases passed. The clean Python 3.13.5 installation passed 63 package tests and two separate Edge walkthroughs, with zero failures or skips. JUnit recorded 374.82 seconds and 76.36 seconds respectively. All 24 installed Phoenix application files matched the release wheel byte-for-byte, and `pip check` found no broken requirements.

| Measurement | Observed |
| --- | --- |
| Fault to first observed incident, real-clock benchmark | 121.35 s, including two 60-second detection windows |
| Detection after window maturity | 0.96 s in the benchmark and 0.73 s in the native socket test |
| Local 1.5B model time | 11.39 s for diagnosis and 3.80 s for the patch proposal |
| Detection to incident resolution | 40.46 s, including the disposable approval |
| Patch execution start to verified health | 16.42 s, including three healthy intervals |
| Sampled memory on the 15.34 GiB Windows system | Peak Ollama process tree 1,188.7 MiB, peak test process 180.0 MiB, lowest available system RAM 0.77 GiB |
| Native dashboard and payment child | Combined peak 135.2 MiB during the socket test |
| Standalone Prometheus 3.13.7 | Target up, 15-second scrape interval, request counter increased from 0 to 1 and the error counter stayed at 0 |

After deployment, both listeners belonged to the installed build on loopback. The dashboard reported fresh telemetry and a healthy target. The persistent payment service returned HTTP 200 and 450 simulated cents for a 500-cent payment with a 50-cent discount.

| Case | What passed on the clean installation |
| --- | --- |
| AT-01 · Detection | The native dashboard and payment child started with an empty incident list. A healthy dummy payment succeeded. Sustained pricing errors then opened one incident within the 60-second allowance after the two detection windows matured. |
| AT-02 · Diagnosis | The local CPU model returned a hypothesis with evidence from the incident. Separate validation checks rejected malformed responses and citations outside the evidence packet. |
| AT-03 · Patch verification | The original pricing code passed two of three checks. The null-discount regression failed. The candidate passed all three in a second offline, non-root container. The tested candidate was eligible for review. |
| AT-04 · Human approval | A rejected restart produced zero executions on real sockets. Disposable policy tests covered expiry, target and payload changes, duplicate submission and simultaneous approvals. Only one concurrent decision could execute. |
| AT-05 · Recovery and escalation | An approved disposable patch executed once and resolved the incident after three healthy intervals. A separate rollback exercise with persistent payment errors reached escalation. |
| AT-06 · Model outage | With a simulated Ollama connection failure, the original incident stayed readable, a second incident opened when metrics stopped, and both reports remained available. |
| AT-07 · Redaction | A synthetic secret and an instruction embedded in a log stayed out of the serialized model request, dashboard and exports. An out-of-scope proposal left the action count and active revision intact. |
| AT-08 · Dashboard and export | Four controlled faults each opened the expected incident. Edge exercised rejection, approval, the viewer timeline, the downloaded postmortem, the patch review and a 390-pixel-wide viewport. The resolved incident exported a parseable benchmark CSV. |

The four fault records and individual passing test names are in [results.json](results.json). The [SRS traceability matrix](../../docs/phase-8/validation.md) maps the functional and nonfunctional requirements to the checks.

## Repeat the checks

On a Windows machine with Python 3.13, Git and Edge, start at the repository root. Have local Ollama running with `qwen2.5-coder:1.5b`, a Linux Docker engine with the `python:3.13-alpine` image cached, and a Prometheus 3.13.7 executable on PATH. The native tests need free loopback ports 8000 and 8001. Use a separate test machine or session with those ports available. [Model and container setup](../../README.md#release-validation-on-a-cpu-laptop)

The following PowerShell commands stage the tests outside the checkout and use Python's isolated mode so the test runner imports the installed wheel. The dependency constraints record the versions used on this Windows laptop.

```powershell
$release = (Resolve-Path releases/0.1.0-build.2).Path
$wheel = Get-Item "$release/phoenix_ai_demo-0.1.0-2-py3-none-any.whl"
$expected = ((Get-Content "$release/SHA256SUMS") -split '\s+')[0]
if ((Get-FileHash $wheel.FullName -Algorithm SHA256).Hash -ne $expected) {
    throw "Wheel checksum mismatch"
}
$stage = New-Item -ItemType Directory -Path (Join-Path $env:TEMP ("phoenix-release-" + [guid]::NewGuid()))
py -3.13 -m venv "$stage/runtime"
$python = "$stage/runtime/Scripts/python.exe"
& $python -m pip install -c "$release/windows-constraints.txt" "$($wheel.FullName)[test,ai,ml,benchmark]" playwright
& $python -m pip check
& $python -m playwright install ffmpeg
Copy-Item tests, ops -Destination $stage -Recurse
$env:PHOENIX_PROMETHEUS = (Get-Command prometheus.exe -ErrorAction Stop).Source
$env:PHOENIX_VERIFY_DEMO = "1"
$env:PHOENIX_RELEASE_BENCH = "1"
$env:PHOENIX_LIVE_TEST = "1"
$env:PHOENIX_BROWSER = "msedge"
$env:PHOENIX_MEDIA_DIR = "$stage/media"
Push-Location $stage
try {
    & $python -I -m pytest tests --capture=tee-sys -o junit_family=legacy -o junit_logging=system-out --junitxml=suite.xml
    if ($LASTEXITCODE -ne 0) { throw "Installed-package suite failed" }
    & $python -I -m pytest tests/record_dashboard.py --junitxml=browser.xml
    if ($LASTEXITCODE -ne 0) { throw "Browser walkthrough failed" }
} finally {
    Pop-Location
    Remove-Item Env:PHOENIX_PROMETHEUS, Env:PHOENIX_VERIFY_DEMO, Env:PHOENIX_RELEASE_BENCH, Env:PHOENIX_LIVE_TEST, Env:PHOENIX_BROWSER, Env:PHOENIX_MEDIA_DIR
}
```

For a new demo, run `& $python -I -m phoenix run` and open the local dashboard. In a second terminal, run the same installed Python executable with `-I -m phoenix key --role approver` to retrieve that account's review key. Keep the local access key private. [Dashboard sign-in and role guide](../../README.md)

## Limits of the measurements

- This was one Windows laptop and one timed missing-discount incident. The clean installation and disposable databases reused the installed OS, Git, Edge, Ollama model and Docker engine. Timing and available memory depend on other workloads. These measurements establish neither a minimum RAM requirement nor a production throughput target.
- The native socket test covered detection and rejection. The timed patch recovery used real clocks, local inference, Git, SQLite and Docker with in-process HTTP between the two FastAPI apps. The Edge walkthrough used a controlled clock and disposable approver. A live recovery on the persistent demo needs its own expiring, single-use dashboard decision.
- An independent review on the same wheel found that one of four responses inferred a payment-service problem from a missing metric although the control payment succeeded. Treat model statements as hypotheses and check the cited evidence. [Four additional probe cases](../../docs/phase-8/independent-probe-review.json)
- Recovery is limited to the registered demo, the listed operations and the tested pricing change. Diagnosis and patch generation require local Ollama. Isolated patch verification also requires the cached Docker image. The acceptance run used no paid API or GPU.
