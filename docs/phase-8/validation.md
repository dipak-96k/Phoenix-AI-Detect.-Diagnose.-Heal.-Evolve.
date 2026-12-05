# Phoenix AI release validation

**Scope.** The release candidate covers one identity-checked FastAPI payment demo at `127.0.0.1:8001`, dummy transactions, a local dashboard, CPU inference and offline patch tests. The designated approver reviews each live recovery. The owner retains the release and publication decision.

**Local result.** On 3 December 2026, all eight acceptance cases had passing local evidence. A fresh Windows Python 3.13.5 environment ran 58 checks against the installed wheel in 302.30 seconds. Two additional Edge walkthroughs passed in 82.16 seconds. One opt-in native-process test was skipped because the existing demo occupied the ports. The wheel's application files matched both the installation and the source checkout. Dependency verification passed.

## What was exercised

| SRS case | Procedure and evidence | Acceptance condition |
| --- | --- | --- |
| AT-01 | Seed the missing-discount 5xx fault, send traffic across two real 60-second windows and read the authenticated incident list. Repeat faults in the four-scenario rehearsal. | One payment-error incident. Detection delay after window maturity is at most 60 seconds. |
| AT-02 | Diagnose with the local 1.5B model on CPU. Submit a malformed or incomplete response and a citation outside the packet in separate interface tests. | A valid hypothesis cites observed evidence and is labeled unverified. Invalid responses fail validation. |
| AT-03 | Request a candidate for the seeded revision. Compare the baseline and proposed rule in detached Git worktree tests using the locally cached container image. | Baseline fails the null-discount test, candidate passes all three. The active release remains the seeded revision until approval. |
| AT-04 | Exercise rejected, expired, altered, duplicate and concurrent decisions, a foreign target, invalid origin, insufficient role and an operation outside the catalog. | A refused decision has zero executions. A valid, single-use request has at most one. |
| AT-05 | Approve an exact disposable patch and poll through sustained health. Separately rehearse persistent payment errors and a bounded retry with the controlled clock. | Three healthy traffic intervals resolve the incident. Persistent failure escalates with an audit record. |
| AT-06 | Force a connection error at the Ollama HTTP boundary, request diagnosis, then pause metrics while that boundary stays unavailable. | The original incident is readable, a second incident opens, freshness shows UNKNOWN and both reports download. |
| AT-07 | Add a synthetic private value and an instruction-like message to an otherwise valid error log. Capture the actual serialized request with a local test transport. Request an out-of-scope candidate in a separate case. | The permitted log ID reaches the model. Both free-text fields stay out of the request, UI and exports. The out-of-scope candidate leaves the demo revision and action count intact. |
| AT-08 | Read the incident as viewer, follow evidence links, download postmortems and parse the CSV. Rehearse the browser at desktop and narrow widths. | The incident, evidence, approval and outcome agree across the dashboard and exports. |

The real-clock patch test uses the production API handlers, worker threads, target identity checks, Git, SQLite, local Ollama and offline Docker. Both FastAPI apps use in-process HTTP transport. Its test approver operates on a temporary database. [Release tests](../../tests/test_release_acceptance.py)

**Native-process follow-up, 4 December 2026.** The same release wheel passed the missing native test in 124.90 seconds. A Linux container ran the dashboard and its managed payment child on real sockets at 127.0.0.1:8000 and :8001 in its own network namespace. A healthy dummy payment succeeded, the seeded fault opened one incident 0.45 seconds after rule maturity, and rejecting the proposed restart produced zero executions. The two processes peaked at 105.6 MiB sampled RSS with one CPU and a 512 MiB container limit. This test uses the deterministic detector and does not load Ollama. The Windows dashboard stayed available for owner review. [Native socket test](../../tests/test_live_demo.py) · [Machine-readable results](results.json) · [Earlier Windows native run](../phase-6-recovery.json)

**Windows native-process follow-up, 5 December 2026.** With both Windows ports free, the installed wheel also passed the native socket test on the laptop in 126.92 seconds using disposable state. Detection followed window maturity by 0.61 seconds. Rejecting the proposed restart left the execution count at zero. The controller and payment child together peaked at 134.8 MiB sampled RSS during the fault. [Recorded results](results.json)

## Measurements and exports

| Installed-wheel benchmark | Measured result |
| --- | ---: |
| Fault injection to first observed incident | 121.67 s |
| Detection delay after the two rule windows matured | 1.59 s |
| Diagnosis workflow | 10.83 s |
| Local model workflow for the patch proposal | 7.06 s |
| Incident detection to resolved state | 56.10 s |
| Recovery execution to verified health | 20.33 s |
| Pricing tests passing before and after the patch | 2/3 → 3/3 |
| Peak sampled Ollama process-tree RSS | 1,144.3 MiB |
| Peak sampled test process RSS, including both apps | 199.0 MiB |
| Lowest available physical memory on the laptop | 1.02 GiB |

The earlier development-environment rehearsal reached 0.42 GiB available memory on the same laptop. Both runs resolved the disposable incident. The 16 GB machine completed the workload with limited headroom. [Recorded measurements](results.json) · [Benchmark CSV](benchmarks.csv)

The benchmark starts at a healthy baseline and polls the APIs every half second. OS scheduling and request time add to that interval. Detection delay starts when the second rule window matures. Fault-to-detection also includes the two windows. Investigation covers the diagnosis workflow, including its checkpoint work. Detection-to-resolution includes model calls, isolated testing, test approval and health verification. Execution-to-verified-health starts at the action's execution audit event.

The CSV preserves the original incident ID, signal, state, initial detection delay, latest successful diagnosis duration, total time to resolution and post-patch exit code. It also includes baseline exit code, test counts and time to resolution for the most recent episode. A reopened incident retains its original opening time. Episode time starts at the most recent reopening. Blank cells indicate unavailable measurements. An exit code of zero means the corresponding tests passed.

Peak RSS is sampled for the Ollama process tree and for the test process hosting both FastAPI applications. The minimum available memory reading covers the entire laptop, including Windows, the WSL2 VM and unrelated applications. Process peaks can occur at different times. The measurements describe this run and do not establish a minimum RAM specification. The default model uses one CPU inference at a time. The [earlier model comparison](../phase-4-cpu-benchmark.json) also includes a 3B run.

## Functional traceability

The evidence index below uses the repository's test modules so each check can be rerun by name or by file. Most tests use temporary data and deterministic clocks. The real-clock benchmark and earlier native socket run supply timing evidence.

| ID | Requirement | Where to verify it |
| --- | --- | --- |
| FR-001 | Register an authorized application | Release test for the persisted target, exact demo ID, environment and health/metrics URLs. Setup rejects a changed base URL. Registration is limited to the commissioned demo. |
| FR-002 | Periodic health checks | Monitoring and dashboard tests record timestamped samples at five-second intervals. |
| FR-003 | Prometheus metrics | Payment tests exercise counters and latency. The benchmark consumes the same metrics endpoint and stores samples for the registered target. |
| FR-004 | Structured logs and correlation | Payment test links response and log request IDs. Release privacy test traces an allowlisted log ID into the diagnosis. |
| FR-005 | Telemetry freshness | Dashboard rehearsal stops collection and checks the retained timestamp and UNKNOWN status. |
| FR-006 | Detection thresholds and sample counts | Commissioning test persists custom values, exercises each threshold and checks migration of older state. Monitoring test exercises immature and mature windows. |
| FR-007 | Deduplication | Repeated unhealthy observations and sustained 5xx traffic produce one incident per active signal. |
| FR-008 | Validated lifecycle | Policy tests exercise invalid transitions, resolution, reopening, bounded retry and escalation. |
| FR-009 | Collect evidence | Monitoring and dashboard cases retain a timestamped metric, correlated logs and the seeded release's Git source. |
| FR-010 | Protect sensitive fields | AT-07 tests the serialized prompt and exported reports. The collector copies permitted fields and discards free-form log fields. |
| FR-011 | Optional ML scores | Offline chronological evaluation produces versioned scores on synthetic held-out windows. Field accuracy remains unevaluated. |
| FR-012 | Local bounded inference | The real-clock benchmark uses local CPU Ollama. Diagnosis unit tests verify the fixed endpoint, schema, budget and CPU option. |
| FR-013 | Structured hypotheses | Local diagnosis tests reject invalid schema, truncation and unknown citations. The release benchmark retains an unverified hypothesis. |
| FR-014 | Degrade during model outage | AT-06 opens a second incident and reads both reports during a simulated transport outage. |
| FR-015 | Authorized repository evidence | The only history is the demo's local bare repository. A full commit ID is required for a source read or detached checkout. Release scope tests reject path and ref inputs. |
| FR-016 | Reviewable patch | Patch review tests check the diff and hashes before promotion. The seeded revision remains active through isolated verification. |
| FR-017 | Enforce patch scope | The candidate schema caps replacement size. Only the reviewed `payment_rule.py` replacement is permitted. An out-of-scope model response produces no saved candidate or action. |
| FR-018 | Fail-before/pass-after | The real-clock benchmark and retained sandbox evidence show the named regression and three passing post-patch tests. |
| FR-019 | Isolated execution | Patch review tests cover timeout cleanup and missing controls. Real container jobs verify effective isolation from inside the process. |
| FR-020 | Explicit approval | Dashboard and policy tests cover rejection, expiry and proposal-only behavior. The benchmark checks zero executions before approval. |
| FR-021 | Approval binding | Policy tests change fingerprint, expiry, target, revision and identity. Every new request needs its own decision. |
| FR-022 | Allowlisted recovery | Policy tests reject an unknown operation, out-of-range limit and unverified patch. Each accepted action targets the managed child. |
| FR-023 | At-most-once execution | Concurrent approvals and repeated form submissions yield one execution. |
| FR-024 | Sustained recovery | Benchmark checks verified recovery after repeated healthy traffic with matching release and instance. Policy tests reject drift. |
| FR-025 | Failure escalation | Recovery walkthrough escalates persistent errors. Policy test exhausts the bounded retry budget. |
| FR-026 | Audit trail | Policy and release tests check proposal, actor, rejection/approval, execution and health verification. SQLite guards audit records against edits and deletion. |
| FR-027 | Incident dashboard | Browser checks cover overview, incident status, evidence, approval and the viewer timeline. |
| FR-028 | Postmortem | Dashboard rehearsal checks facts, unverified explanations, citations, decisions and downloadable text/JSON. |
| FR-029 | Controlled faults | Four dashboard exercises run against the registered demo. Child-key and target-identity checks guard the fault endpoints. |
| FR-030 | Benchmark export | The viewer CSV has detection, investigation, recovery and before/after test outcomes. Release tests cover both complete and missing measurements. |

[Monitoring](../../tests/test_monitoring.py) · [Payments](../../tests/test_payments.py) · [Local diagnosis](../../tests/test_local_diagnosis.py) · [Patch review](../../tests/test_patch_review.py) · [Policy](../../tests/test_policy.py) · [Recovery walkthrough](../../tests/test_recovery_walkthrough.py) · [Dashboard scenarios](../../tests/test_dashboard_rehearsal.py) · [ML evaluation](../../tests/test_evaluation.py) · [Browser walkthrough](../../tests/record_dashboard.py)

## Nonfunctional traceability

| ID | Criterion | Evidence and scope |
| --- | --- | --- |
| NFR-001 | Zero paid runtime dependencies | The full rehearsal uses local Python, Git, SQLite, Ollama and Docker. Package, model and image downloads are one-time setup dependencies. |
| NFR-002 | 16 GB CPU laptop | Windows reports 15.34 GiB physical RAM. See the measured peaks and system headroom above. |
| NFR-003 | Detect within 60 s after maturity | The real-clock benchmark asserts the bound and exports the observed delay. |
| NFR-004 | Availability during model outage | AT-06 uses fault injection at the model connection and real dashboard/collector handlers. |
| NFR-005 | Authorized state changes | Role, origin, CSRF, exact fingerprint, expiry, target identity and deterministic action checks. Test payments and operator-triggered lab simulations use dummy state. |
| NFR-006 | Sandbox isolation | Each test has 0.5 CPU, 128 MiB RAM, 32 processes and a 25-second limit. The non-root container checks its read-only root, disabled networking and cleared environment. |
| NFR-007 | Sensitive fields | AT-07 verifies the same synthetic secret across the model input, dashboard, audit and reports. |
| NFR-008 | Observability | Incident timelines contain workflow requests and outcomes. New model-run records give the task, local model, outcome and elapsed seconds. Recovery events record observations and decisions. Earlier records retain the fields available at the time. |
| NFR-009 | Maintainability | Tests cover monitoring, policy, model validation, packaging and the dashboard. Pydantic models, typed graph state and detector configuration define interface contracts. Legacy internal functions still have partial type annotations. |
| NFR-010 | Idempotence and interruption | Concurrent decisions execute once. Interrupted verification escalates. Interrupted investigation returns to OPEN for review or another run. |
| NFR-011 | One operator workflow | The browser walkthrough follows the incident from evidence through approval to the resolved viewer timeline and report download. |
| NFR-012 | Local portability | The same wheel passed native-socket tests on Windows and Linux. The README covers setup on both systems. The manually dispatched GitHub workflow also enables the native test. |
| NFR-013 | Transactional persistence | Incident decisions and their audit entries share SQLite transactions. A persisted execution intent precedes external effects. Interruption escalates for review across the process boundary. |
| NFR-014 | One inference at a time | The controller rejects a second investigation while the first holds the local model lock. Run one controller per authorized target. |
| NFR-015 | Transparent hypotheses | AI and deterministic explanations are labeled unverified. The tested candidate, execution decision and verified health each have separate evidence. |

## Owner acceptance and release

1. **Verify the clean setup.** Follow the [Windows setup and incident walkthrough](../../README.md) with a new private state directory when ports 8000 and 8001 are free. Use the seeded demo and the default 1.5B model.
2. **Make the live decision.** In the named demo, inspect the incident, target, exact action, fingerprint and expiry. Reject the first request. To demonstrate recovery, request a fresh action and personally approve it. Check the audit timeline and sustained health result.
3. **Review publication.** Inspect the screenshots, walkthrough, postmortem and measured results. Decide whether to publish and tag v1.0. The repository currently identifies the package as a development release. A GitHub-hosted CI result requires the workflow to be on GitHub and dispatched. Optional anomaly detection still requires representative human-reviewed labels to evaluate field performance.

P-047 through P-051 have local test, measurement, setup and walkthrough evidence. The hosted CI receipt and the owner's release decision remain open. P-052 has a disposable walkthrough recording. Public release and tagging remain with the owner. [Manual CI workflow](../../.github/workflows/acceptance.yml) · [Four scenario results](../phase-7/scenarios.json) · [Walkthrough recording](../phase-7/restart-walkthrough.webm) · [Sandbox evidence](../phase-5-patch-verification.json)
