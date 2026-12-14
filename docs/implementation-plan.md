# Phoenix AI implementation plan

The first release should let a developer open the dashboard, see why a local payment failed, inspect the evidence and confirm whether the approved recovery worked. Aim for the first visible result by day 10 and a working incident detector by day 20. Add the language model once the detector can produce trustworthy evidence.

The proposed schedule follows the project's 90-day checklist, roughly 12–13 weeks at 2–3 hours per day. Days are estimates. Advance when the phase's demonstration passes. The SRS defines acceptance, the technical specification supplies design defaults, and the planning checklist supplies task IDs P-001 through P-052.

## Starting point

The owner selected Apache License 2.0 and authorized one FastAPI payment service at `127.0.0.1:8001`, backed by SQLite and dummy transactions. Phoenix can monitor, diagnose, propose fixes and test in isolation. Restart, rollback, application code promotion and configuration changes each need an explicit dashboard decision bound to one incident, target and exact action. The implementation uses five-minute, single-use approval requests. Only the managed demo child is eligible for recovery.

### Development status

| Area | Implemented | Remaining acceptance work |
| --- | --- | --- |
| Setup, demo and monitoring | Apache license, local-only service, bounded fault lab, SQLite, JSON logs, Prometheus exposition, native polling and incident dashboard. A Windows run reproduced the null-discount defect and opened one incident. A standalone collector observed a healthy scrape and a dummy payment. [Scrape and payment evidence](phase-8/validation.md#standalone-prometheus-on-10-december-2026) | Complete for the authorized demo. |
| ML and investigation | The dashboard saved a local 1.5B diagnosis and four LangGraph checkpoints. Both model sizes completed the CPU comparison. Four fresh incidents tested the revised probe prompt. All four responses described the observations, and one inferred a payment-service issue from missing telemetry. [Independent review](phase-8/validation.md#independent-probe-diagnosis-review-on-14-december-2026) | Review representative labels for optional Isolation Forest evaluation. Unsupported causal claims in probe diagnoses remain a known limitation. |
| Patch and recovery | The local model's proposed fix passed the Phase 5 Docker check. Phase 6 exercises cover rejection, expiry, duplicate approval, sustained recovery and escalation using disposable data. | Owner review of the verified candidate and a live dashboard decision on the named demo. The live restart demonstration remains open. |
| Dashboard and release | Build 2 was exercised from a clean Windows installation and deployed on loopback. The release includes all eight acceptance results, four disposable fault records, a real-clock CPU benchmark and the Edge walkthrough. [Release artifacts](../releases/0.1.0-build.2/README.md) | Live recovery on the persistent demo requires an incident-specific dashboard decision. The owner decides when to tag v1.0. |

The dates below are the original estimates for planning. The repository and tests are the record of implemented work.

The project uses the existing Phoenix AI repository on `main`. At planning time its only tracked file was the README. A local check on 28 November 2026 found Windows 11, 15.3 GiB of RAM visible to Windows, 93.2 GiB free on the workspace drive, Git, and Python 3.13.5. The WSL command works and reported zero installed Linux distributions. Docker, Ollama and Prometheus executables were absent from the current shell's search path. Check for an existing installation before installing a second copy.

Use SQLite, JSON logs, Prometheus and a small FastAPI web UI for the first release. Choosing FastAPI to serve the UI is a project recommendation that keeps a second frontend toolchain optional. The runtime budget is ₹0 in additional paid APIs or hosting. Account for local disk, RAM, electricity and model downloads.

## How to use ChatGPT Plus

Use ChatGPT to review requirements, explain decisions and critique results. Use Codex in this checkout to implement a small task, run tests and prepare a reviewable change. Phoenix itself calls **local Ollama** for diagnosis and patch proposals. The complete demo should run with ChatGPT closed and without an OpenAI API key. Plus includes Codex access subject to plan limits. OpenAI API billing is separate. [Codex plan access](https://help.openai.com/en/articles/11369540-using-codex-with-your-chatgpt-plan) · [ChatGPT Plus and API billing](https://help.openai.com/en/articles/6950777-what-is-chatgpt-plus)

For each 2–3 hour session, pick one checklist item or a small related pair. Give Codex the requirement, a normal case, a failure case and the evidence you expect. Spend the last part of the session inspecting the result. Record the task IDs, commit or test output, open decision and next task in the backlog. This gives the next session a starting point even if a usage limit interrupts work. Once a week, review evidence, resource use and the next three tasks.

| 30-day work block | What you can demonstrate at the end |
| --- | --- |
| Month 1 · Phases 0–3 | Trigger one failure, watch one incident open and explain whether ML improved detection. |
| Month 2 · Phases 4–5 | Trace a local AI diagnosis to its evidence and show a regression test failing before the patch and passing afterward. |
| Month 3 · Phases 6–8 | Approve or deny a specific recovery, verify the outcome in the dashboard and repeat the full release demo. |

**Example for the first coding session after setup**

> Implement P-006 and P-007 for the local demo payment service. Add health, payment and Prometheus metrics endpoints with structured JSON logs and request IDs. Show that one normal payment succeeds, increments the request counter and can be found in the log by request ID. Run the relevant tests and summarize the evidence.

## Phases and completion checks

### Phase 0 · Agree on scope and prepare the machine · Days 1–3 · P-001–005

- **Build with Codex.** Write the scope, incident states, roles, local permissions and retention policy. Prepare a Python environment, a suitable ignore file, the chosen license and a backlog with the checklist IDs. Reuse the existing repository and README.
- **Your part.** The license, target and approval policy are confirmed above. Use separate local access keys for viewer, operator or approver sessions when demonstrating the roles. Handle administrator or reboot prompts if you choose the Windows container setup.
- **Done when** the scope and state transitions are recorded, Python can run a smoke test, and the backlog identifies who owns each decision. Record the WSL and container status now. Native Python can carry the early phases while container setup is pending.

### Phase 1 · Build a demo service that can fail predictably · Days 4–10 · P-006–010

- **Build with Codex.** Implement FastAPI health, payment and metrics endpoints, JSON logs with request IDs, a demo-only fault switch and pytest coverage. Package the service for a container when the engine is ready.
- **Your part.** Open the service locally and follow one healthy payment and one seeded failure. Confirm this is the application you want to demonstrate.
- **Done when** the healthy and faulted paths are repeatable, the matching request is visible in the log, and resetting the switch restores the baseline. Save the test report and sample telemetry.

### Phase 2 · Detect the first incident · Days 11–20 · P-011–016

- **Build with Codex.** Register the one allowed service. Collect health, request count, HTTP 5xx rate, latency and JSON logs. Add minimum traffic, consecutive-window checks and duplicate suppression. Store incidents and events in SQLite and expose list and detail APIs. Make retention configurable.
- **Your part.** Review a normal traffic run, a sustained spike and a stopped collector. Choose detector thresholds after seeing the results.
- **Done when** normal traffic stays quiet, repeated 5xx errors open one incident, and stale telemetry reads `UNKNOWN`. Target detection within 60 seconds **after the rule window matures**. Record both the fault start and window maturity so the timing can be reproduced. Covers FR-001–009 and AT-01.

### Phase 3 · Evaluate whether machine learning helps · Days 21–30 · P-017–021

- **Build with Codex.** Generate labeled normal and fault windows. Split them chronologically into training, validation and test sets. Compare deterministic rules with Isolation Forest on held-out data using precision, recall, F1 and false alerts.
- **Your part.** Check that the labels match what happened. Decide whether the optional model adds enough value to enable.
- **Done when** the comparison is reproducible and the decision is documented. If enabled, attach a versioned score to incidents and retain rule-based detection. The SRS makes FR-011 optional. A recorded deferral lets Phase 4 proceed with the Phase 2 detector.

### Phase 4 · Generate an evidence-backed diagnosis locally · Days 31–45 · P-022–027

**Windows acceptance run, 29 November 2026.** The dashboard moved payment incident `3d52a1bd` to `HYPOTHESIS_READY` in 22.36 seconds. The local 1.5B model cited recorded evidence. The rollback proposal had expired, and the payment service remained healthy.

Both models then ran from an unloaded state, one at a time, with the same saved evidence on an eight-core CPU and 15.34 GiB of RAM visible to Windows. Peak memory below is the sampled sum of resident memory for the Ollama server and its children. Available RAM includes the effect of other programs running during the test. [Full benchmark output](phase-4-cpu-benchmark.json)

| Model | Elapsed | Peak Ollama memory | Lowest available system RAM | Review of this diagnosis |
| --- | ---: | ---: | ---: | --- |
| Qwen2.5-Coder 1.5B | 15.56 s | 1,179 MiB | 1.08 GiB | Identified a possible discount type mismatch. It cited metrics and an error log, omitted the Git citation and gave a generic test. |
| Qwen2.5-Coder 3B | 26.01 s | 2,100 MiB | 0.38 GiB | Cited the log and Git revision but incorrectly attributed the type error to a negative payable amount. |

Keep 1.5B as the laptop default. Four controlled requests checked the explanations against the same demo revision. For a 500-cent payment, discounts of 0 and 500 returned HTTP 200, explicit null returned HTTP 500 with `DISCOUNT_TYPE_ERROR`, and 501 returned HTTP 422 during input validation. The original log omits the triggering input. The null case reproduces the defect, while the historical cause remains a hypothesis.

- **Build with Codex.** Collect bounded logs, metrics, stack frames and recent changes from the authorized repository. Redact sensitive fields before display or inference. Build a checkpointed LangGraph workflow with one local model call at a time. Validate its structured root-cause analysis with Pydantic, including source references, uncertainty and a proposed verification test.
- **Your part.** Approve the Ollama installation and model download. Benchmark Qwen2.5-Coder 1.5B first and compare 3B if memory permits. Inspect at least one diagnosis against its cited evidence. Choose the model using measured RAM, latency and the quality of its answer. [Ollama model variants](https://ollama.com/library/qwen2.5-coder)
- **Done when** a real local model produces a diagnosis with traceable evidence, bad output is rejected, and stopping Ollama leaves detection and incident reads working. Record interrupted-run behavior and show that a test secret is absent from prompts, reports and UI. Covers FR-009–015 and AT-02, AT-06 and AT-07.

### Phase 5 · Verify a proposed patch · Days 46–60 · P-028–034

**Acceptance run, 29 November 2026.** Incident `3d52a1bd` reached `VERIFIED_CANDIDATE`. The local 1.5B model proposed treating a null discount as zero. At the recorded demo revision `969ed127`, each version ran the same three tests using the same local Python image. [Recorded diff, image, hashes and test results](phase-5-patch-verification.json)

| Input for a 250-cent payment | Original rule | Proposed rule |
| --- | --- | --- |
| Discount of 0 cents | Passed · 250 cents | Passed · 250 cents |
| Discount of 40 cents | Passed · 210 cents | Passed · 210 cents |
| Explicit null discount | Failed | Passed · 250 cents |

The isolated investigation job took 9.24 seconds from request to audited result. Two offline containers in the dedicated `PhoenixDocker` WSL2 guest each verified their runtime restrictions before loading the rule. The worker used the saved proposal and incident while the dashboard and payment service were offline. The audit recorded zero recovery executions. The previous rollback request had expired. Owner review and any decision to promote the patch are pending.

- **Build with Codex.** Start a disposable Git worktree at the exact failing commit. Reproduce an ordinary application defect, such as a missing optional discount. Record the failing regression test. Ask Ollama for a small diff, enforce path and size limits, and run the regression, existing suite, lint and security checks using the configured test commands.
- **Your part.** Make the container engine available. Review the diff, changed files and before/after test evidence. Decide whether you would accept the fix for review.
- **Done when** the same regression fails before and passes after the patch, the other checks pass, and the primary checkout is untouched. Save the base commit, diff hash and test outputs. Generated tests run without network or secrets in a non-root sandbox with CPU, RAM and time limits. A working container or equivalently restricted runner is required to pass this gate. Covers FR-015–019 and AT-03.

### Phase 6 · Approve and verify recovery · Days 61–70 · P-035–040

**Automated acceptance, 29 November 2026.** Two in-process walkthroughs exercised the dashboard and the payment service with real SQLite and Git in temporary directories. A test approver rejected the first rollback and approved a fresh request. Each rejection produced zero executions. Submitting the approval twice produced one execution. In the first case the 250-cent payment succeeded and the incident resolved after three healthy intervals. In the second case a separate simulated payment fault continued returning HTTP 500, and the incident escalated at 60 seconds. These observations use a controlled test clock. [Recorded recovery evidence](phase-6-recovery.json)

The controller allows the first execution and one separately approved retry per incident episode. It rechecks the owned target and expiry at execution, and verifies the resulting instance, revision and applicable configuration. The audit records each observation and the reason for escalation. The saved Phase 5 incident is reserved for the owner's live decision.

**Owner acceptance still open.** In the normal local session, use a health-failure incident to reject one restart request and review a fresh request. If you approve it, refresh the incident until the controller reports the recovery outcome, then export the report. The named process is the native FastAPI demo at `127.0.0.1:8001`. Docker isolates the patch tests. A separate **Apply verified payment patch** request is available on the saved pricing incident. [Dashboard walkthrough](../README.md#review-a-recovery-in-phase-6)

- **Build with Codex.** Implement the approval screen or API and a separate controller for restarting the named demo container or rolling it back to a known-good image. Check role, exact action and target, image/version where relevant, expiry, current state and duplicate requests. Record approvals and outcomes transactionally in the audit trail.
- **Your part.** Select the named target and known-good image. Act as approver for one rejection and one authorized recovery. Review the exact operation, evidence and expiry each time. An optional GitHub patch PR has its own approval.
- **Done when** denied, expired, altered or unknown-target requests cause zero executions, and repeating an approved request executes at most once. Resolve only after health and error rates recover for the observation window. Failed recovery exhausts bounded retries, escalates and retains evidence. Covers FR-020–026 and AT-04–05.

### Phase 7 · Build the dashboard and rehearse the demo · Days 71–80 · P-041–046

**Automated rehearsal, 3 December 2026.** The dashboard and payment API used disposable SQLite databases and Git histories. The monitoring clock advanced in five-second steps. The restart case replaced the in-process payment app and exercised the same identity, approval and health checks as the native supervisor. The patch case called local Ollama and used the restricted Docker runner. [Recorded scenario results](phase-7/scenarios.json)

| Scenario | Observed result |
| --- | --- |
| Forced payment errors | One payment incident opened with a log citing `DEMO_FORCED_ERROR`. |
| Paused metrics | Freshness became `UNKNOWN` and the last successful scrape stayed visible. |
| Unhealthy service | The test approver rejected one request and approved a new restart. One execution produced three healthy intervals and the incident resolved. |
| Missing discount | The evidence linked the error log and pricing rule. The original passed two of three tests and the local model’s candidate passed all three in Docker. The incident reached `VERIFIED_CANDIDATE` with zero recovery executions. |

The earlier owner restart request on incident `67e6cc94` expired with zero executions. The owner's live approval walkthrough remains open.

The recorded browser session shows the overview update after a fault, both dashboard decisions, the viewer’s resolved incident timeline and the postmortem download. [Walkthrough video](phase-7/restart-walkthrough.webm) · [Sample postmortem](phase-7/sample-postmortem.txt)

- **Build with Codex.** Display application health and freshness, incident list and timeline, cited evidence, hypotheses, patch diff, test results, approval decisions and recovery status. Add a downloadable postmortem that distinguishes observed facts from unverified explanations.
- **Your part.** Walk through four controlled scenarios on the designated demo only. Try a forced payment error spike (one incident), paused demo metrics (freshness becomes unknown), an unhealthy service (approved restart and observed recovery), and a missing-discount bug (verified patch). In the rehearsal, show one rejected action and one sustained recovery. Capture the walkthrough and screenshots.
- **Done when** all four scenarios have expected and observed results, and a viewer can follow at least one full incident from detection to verified recovery using the UI. Show that a reviewable patch and a restart or rollback are distinct outcomes. Covers FR-027–029 and the dashboard/report portion of AT-08.

### Phase 8 · Prove the release on your PC · Days 81–90 · P-047–052

The clean Windows installation and localhost deployment were completed on 14 December 2026. The measurement record includes the installable wheel, eight acceptance outcomes and limits on interpreting the timings. The requirement mapping is available separately. [Build 2 results](../releases/0.1.0-build.2/README.md) · [SRS traceability](phase-8/validation.md)

- **Build with Codex.** Run AT-01 through AT-08 and map every High-priority requirement to evidence. Include authorization, invalid transitions, interrupted workflows, duplicate requests, resource caps, redaction and checks that untrusted log text cannot authorize an action. Export detection, investigation and recovery timings, test outcomes, model latency and peak RAM. Document reproducible setup, architecture, screenshots and limitations.
- **Your part.** Follow the README from a clean local setup. Inspect the evidence, approve the release scope, and decide when to publish the walkthrough and tag v1.0.
- **Done when** all High-priority requirements pass, the four demo faults and one verified patch are repeatable, the dashboard and benchmark exports work, and the entire demo runs on the target hardware without a paid service. Record optional deferrals, actual measurements and any remaining limitations. Completes FR-030 and AT-08. Check all NFR-001–015 at release.

## Manual setup and decisions

| When | What needs your involvement | How you know it is ready |
| --- | --- | --- |
| Start | The owner has confirmed the license, demo target and human approval policy. GitHub sign-in is relevant when publishing issues, PRs or releases. | The repository includes the license and this decision record. |
| Before using Linux containers | Set up a WSL2 Linux distribution if using this route. For Ubuntu, run `wsl --install -d Ubuntu` in an administrator terminal, restart if prompted, then complete the Linux username and password setup. | `wsl --list --verbose` lists the chosen distribution at version 2. [Microsoft WSL setup](https://learn.microsoft.com/en-us/windows/wsl/install) |
| By Phase 2 | Completed on the development laptop with a temporary local Prometheus binary. A permanent collector is optional. | The target reported `UP` and the request counter went from 0 to 1. [Repeat the standalone check](../README.md#check-the-demo-with-standalone-prometheus-optional) |
| By Phase 4 | Allow Ollama and the chosen local model to download. Once Ollama is running, use `ollama run qwen2.5-coder:1.5b` for the first interactive check. Choose a model after timing the same incident on this machine. | A model is listed locally, returns a valid response, and the recorded run includes peak RAM and elapsed time. |
| By Phase 5 | Completed on the development laptop using Docker Engine in the project-specific `PhoenixDocker` WSL2 guest. On a new machine, enable a local Linux container engine and prefetch the test image. | `wsl -d PhoenixDocker --cd / --exec docker version` shows the client and server on this laptop. Both test containers passed their isolation checks. |
| During development | Review detector thresholds, optional ML, model choice, data retention and permitted paths and actions. Review the patch evidence and personally approve or reject recovery in the demo. | The backlog records the decisions. The action audit records each approval, expiry, target and outcome. |
| Before public release | Review redacted screenshots and reports, approve publication, and confirm the setup works from the written instructions. | Release evidence includes a reproducible run, four scenario records, benchmark export and the approved tag and walkthrough. |

Codex can prepare the project environment, dependency files, code, migrations, tests, local configuration, sandbox policy, backlog drafts, benchmark scripts and documentation. Ordinary build tasks do not require manual typing. The work that needs you is choosing project policy, granting machine or account permissions, judging demo results and approving recovery or publication.

## Release evidence to keep

| Acceptance test | Evidence to retain |
| --- | --- |
| AT-01 | Healthy baseline, fault timestamp, mature rule window, one incident ID and detection time. |
| AT-02 | Redacted evidence packet, cited local-model diagnosis and a rejected invalid response. |
| AT-03 | Failing commit, regression output before and after, reviewed diff hash and sandbox results. |
| AT-04 | Audit entries for denied, expired, altered, unknown and repeated requests with execution counts. |
| AT-05 | Sustained healthy recovery and a separate failed recovery that reaches escalation. |
| AT-06 | Incident detection and dashboard reads succeeding during an Ollama outage. |
| AT-07 | Redaction results for model input, UI and exported reports using a synthetic test token. |
| AT-08 | Dashboard walkthrough, four scenario records, postmortem and CSV or JSON benchmark export. |

Keep the scope to one disposable service until these checks pass. PostgreSQL, a separate Next.js frontend, Kubernetes, multi-tenancy and hosted production recovery are outside the proposed first release.
