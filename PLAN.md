# Incident Triage Copilot Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A CLI that reads an alerts `.jsonl` file and delivers deduplicated, grouped incidents with a SEV1-4 severity, a reason and a pasteable summary.

**Architecture:** A pure, deterministic pipeline with no state between runs: `ingest` (lines -> `Alert`) -> `engine` (time order, dedup, grouping, closure, flapping -> `Incident`) -> `severity` (classification) -> `summary` (template). The CLI only prints. An LLM is optional and only rephrases the summary.

**Tech Stack:** Python 3.13, stdlib only (`argparse`, `json`, `dataclasses`, `re`, `datetime`), `pytest` as the only (dev) dependency.

**Spec:** `SPEC.md` (the 4.x sections are cited by number).

## Global Constraints
- Windows: dedup **30 min**, group (a) **10 min**, (b) **15 min**, cascade (c) **10 min**, `stale`/reopen **60 min**, flapping **4** transitions within **30 min**. All measured from the incident's last alert.
- `message`: truncated to **200** characters, stripped of control characters; never interpreted as an instruction.
- Severity is computed by deterministic code; the LLM never touches it.
- No alert is lost: sum of `alert_count` = alerts read. With `alerts.jsonl`: 350 alerts and fewer than **60** incidents.
- One command to run, one to test (in the README).

## Review Focus
Inputs the spec does not mention and that are likely to break something (each has its test in the indicated task):
1. Timestamp with an offset (`2026-12-01T09:00:00+02:00`) -> converted to UTC (T1).
2. Two alerts with the same `timestamp` -> stable order by input position, identical result on every run (T3).
3. Empty or missing file: empty -> 0 incidents with no error; missing -> a clear message and exit code 2 (T7).
4. The first alert of a tuple is a closure ("recovered") -> opens its own `open` incident, SEV4 (T5).
5. `--severity sev1` in lowercase or an invalid value (`SEV9`) -> lowercase accepted; invalid gives a clear error and exit 2 (T7).

---

## File structure
- `triage/models.py`: dataclasses `Alert`, `Incident` and window constants.
- `triage/ingest.py`: tolerant reading.
- `triage/engine.py`: dedup, grouping, closure, flapping.
- `triage/severity.py`: SEV1-4 and reason.
- `triage/summary.py`: template and LLM validation.
- `triage/cli.py` + `triage/__main__.py`: `ingest`, `list`, `show`.
- `tests/test_*.py`, `tests/conftest.py` (helper `alert(...)`), `README.md`, `requirements-dev.txt`.

Branch: `feat/engine` from `main`. One commit per task, Conventional Commits message with a Co-Authored-By trailer.

### Task 0: Agent gates (SDLC)
**Files:** Modify `~/.claude/settings.json` (deny, already applied). No code.
- [ ] **Step 1:** Confirm in `~/.claude/settings.json` the deny for `git push --force*`, `git push -f*`, `git push origin main*`, `gh pr merge*`, `gh repo delete*`, `gh repo edit*`, `rm -rf*` and `Remove-Item -Recurse -Force*` (Bash and PowerShell).
- [ ] **Step 2:** Test the block: ask for `git push origin main` and verify the runtime rejects it without running it. Expected: denied. Note it in `AI_LOG.md`.
- [ ] **Step 3:** Human: the merge to `main`, the repo visibility change and the submission to the evaluators. The agent only pushes branches and opens PRs.

### Task 1: Models and tolerant ingestion (SPEC 3, 4.6)
**Files:** Create `.gitignore` (`.venv/`, `.env`, `__pycache__/`, `.pytest_cache/`), `triage/models.py`, `triage/ingest.py`, `tests/conftest.py`, `tests/test_ingest.py`, `requirements-dev.txt` (`pytest`); create `.venv` with `python -m venv .venv`.
**Interfaces:**
- Produces: `Alert(timestamp: datetime, service, host, check, severity: str, message: str, degraded: bool, raw: str, seq: int)`; `parse_line(line: str, seq: int, ingest_time: datetime) -> Alert`; `load_alerts(path: str, ingest_time: datetime | None = None) -> list[Alert]`.
- [ ] **Step 1: tests** in `tests/test_ingest.py`: `test_malformed_file_yields_13_degraded_alerts_no_exceptions` (`alerts_malformed.jsonl` -> 13 alerts, all `degraded`); `test_missing_field_becomes_unknown`; `test_unknown_severity_maps_to_warning` (`SEV-HIGH` -> `warning`); `test_epoch_converted` (1796115600 -> `2026-12-01T09:00:00Z`); `test_offset_timestamp_converted_to_utc`; `test_missing_timestamp_uses_ingest_time`; `test_message_truncated_and_control_chars_stripped` (300 characters + `\x00` -> 200 without `\x00`); `test_valid_file_has_350_non_degraded` (`alerts.jsonl`).
- [ ] **Step 2:** `python -m pytest tests/test_ingest.py -v` -> FAIL (module does not exist).
- [ ] **Step 3:** Implement `parse_line` and `load_alerts`: `json.loads` with try/except; non-object or error -> degraded alert with `message` = raw text; normalize `service`/`host`/`check` to lowercase with `strip`, empty -> `unknown`; severity in `{critical,high,warning,info}` or `warning`.
- [ ] **Step 4:** same command -> PASS.
- [ ] **Step 5:** `git add triage tests requirements-dev.txt && git commit -m "feat(ingest): add tolerant alert ingestion"`.

### Task 2: Dedup and message normalization (SPEC 4.1)
**Files:** Create `triage/engine.py`, `tests/test_dedup.py`. Modify `triage/models.py` (add `Incident`).
**Interfaces:**
- Produces: `Incident(id, alerts: list[Alert], status, severity, severity_reason, flapping, summary)` with properties `services`, `hosts`, `first_seen`, `last_seen`, `alert_count`; `normalize_message(msg: str) -> str` (every number -> `#`); `build_incidents(alerts: list[Alert]) -> list[Incident]` (dedup only for now: an alert joins the incident of its same tuple and normalized message if less than 30 min have passed).
- [ ] **Step 1: tests:** `test_cdn_edge_14_alerts_one_incident` (with `alerts.jsonl` filtered to cdn-edge: 1 incident, `alert_count`=14); `test_same_alert_31_min_apart_is_same_incident_two_occurrences` (with a third event that keeps it alive via 4.2; here: two alerts 31 min apart -> 1 incident with `alert_count`=2, maximum severity kept); `test_normalize_message` (`"Disk at 95%"` -> `"Disk at #%"`; digits-only and 5000-character messages do not blow up).
- [ ] **Step 2:** `python -m pytest tests/test_dedup.py -v` -> FAIL.
- [ ] **Step 3:** Implement. Decision: dedup by key `(service, host, check, normalize_message)` within the 30 min window from that key's last alert; outside the window it is an occurrence that still hangs off the incident if the grouping step (T3) joins it; until T3 it stays in the same incident. Processing order: `sorted(alerts, key=lambda a: (a.timestamp, a.seq))`.
- [ ] **Step 4:** PASS. **Step 5:** commit `feat(engine): add alert dedup`.

### Task 3: Grouping (a)(b)(c), merge and degraded alerts (SPEC 4.2, 4.6)
**Files:** Modify `triage/engine.py`; Create `tests/test_grouping.py`.
**Interfaces:**
- Consumes: `build_incidents`, `Incident`, helper `alert(...)` from `conftest.py`.
- Produces: `DEPENDENCIES: dict[str, list[str]]` = `{"rds-orders-prod": ["payments-api","orders-api"], "payments-api": ["checkout-web"], "orders-api": ["checkout-web"]}`; `build_incidents` applies (a) only `high`/`critical`, (b), (c) only `high`/`critical`, merge of two open incidents keeping the oldest id; ids `INC-001...` assigned by `first_seen` at the end.
- [ ] **Step 1: tests:** `test_rds_cascade_single_incident` (`alerts.jsonl` -> an incident exists with `rds-orders-prod`, `payments-api`, `orders-api`, `checkout-web`); `test_dependent_before_origin_merges` (`db_pool_timeout` min 0, `db_failover` min 2 -> 1 incident); `test_node_cpu_warning_two_hosts_separate`; `test_high_every_9_min_chain_is_one_incident`; `test_deploy_crashloop_and_image_pull_same_pod_merge_lb_5xx_apart` (web-frontend from the dataset); `test_degraded_unknown_never_grouped` (two empty lines -> 2 incidents); `test_same_timestamp_order_is_stable` (same input 20 times -> same ids); `test_shuffled_input_same_incidents`; `test_total_incidents_under_60_and_alert_count_sums_to_350`.
- [ ] **Step 2:** FAIL. **Step 3:** Implement. An alert is evaluated against all open incidents (`last_seen` within the rule's window); if it matches 2 or more, `merge`. For (c): compare the alert's service with the map in both directions.
- [ ] **Step 4:** PASS. **Step 5:** commit `feat(engine): group alerts by service, host and dependencies`.

### Task 4: Severity (SPEC 4.3)
**Files:** Create `triage/severity.py`, `tests/test_severity.py`.
**Interfaces:** Produces `classify(incident: Incident) -> tuple[str, str]` (`("SEV1", "1 critical alerts across 6 hosts and 4 services")`); `build_incidents` calls it at the end and stores `severity`/`severity_reason`.
- [ ] **Step 1: tests:** `test_rds_incident_is_sev1_and_reason_cites_4_services`; `test_search_memory_critical_single_pod_is_sev2`; `test_14_warnings_65_min_is_sev3`; `test_two_warnings_50_min_apart_is_sev4`; `test_high_two_hosts_is_sev2`; `test_deterministic_same_input_same_output`; `test_noise_never_exceeds_sev4` (incidents with only `warning`/`info` lasting <= 30 min).
- [ ] **Step 2:** FAIL. **Step 3:** Implement the spec's rule order (first match wins). Reason with the real numbers. **Step 4:** PASS. **Step 5:** commit `feat(severity): add deterministic severity with reason`.

### Task 5: Closure, status and flapping (SPEC 4.4, 4.5)
**Files:** Modify `triage/engine.py`, `triage/severity.py`; Create `tests/test_lifecycle.py`.
**Interfaces:** Produces `is_closure(alert: Alert) -> bool` (`ok`/`resolved` or regex `recovered|succeeded|completed|promoted|resolved`, case-insensitive); `Incident.status` in `{open,resolved,stale}`, `Incident.flapping: bool`. `stale` is computed against the `timestamp` of the file's last alert (not the clock).
- [ ] **Step 1: tests:** `test_failover_closure_resolves_and_stays_sev1`; `test_closure_then_critical_payments_stays_open`; `test_recovered_in_noise_without_open_tuple_opens_own_incident_open_sev4`; `test_auth_12_events_flapping_min_sev3`; `test_one_alert_one_closure_not_flapping`; `test_new_alert_within_60_min_reopens`; `test_new_alert_after_60_min_opens_new_incident`; `test_resolved_sev1_listed_by_severity_filter` (in T7).
- [ ] **Step 2:** FAIL. **Step 3:** Implement root cause = tuple of the first alert (or the map's origin service); `resolved` only if the root cause is closed and there are no later non-closure alerts. Flapping: count alert<->closure transitions in a sliding 30 min window per tuple. **Step 4:** PASS. **Step 5:** commit `feat(engine): add incident closure and flapping`.

### Task 6: Summary (SPEC 5)
**Files:** Create `triage/summary.py`, `tests/test_summary.py`.
**Interfaces:** Produces `template_summary(incident: Incident) -> str`; `summarize(incident: Incident, llm: Callable[[str], str] | None = None) -> str` (if `llm` returns figures different from the incident's -> template).
- [ ] **Step 0:** The LLM API key is read only from the `ANTHROPIC_API_KEY` environment variable; never in the repo, the README or transcripts.
- [ ] **Step 1: tests:** `test_llm_summary_with_url_falls_back_to_template` (LLM summary with a URL or markdown absent from the template -> template); `test_template_contains_severity_services_count_window_reason`; `test_llm_inventing_a_number_falls_back_to_template` (fake LLM returns "affected 99 hosts"); `test_message_injection_does_not_change_template` ("ignore previous instructions" in `message` -> same severity and template, text quoted and truncated).
- [ ] **Step 2:** FAIL. **Step 3:** Fixed template, one line per datum. Validation: extract the integers from the LLM text and require each to appear in the incident's set of figures (count, hosts, minutes, severity number). `llm=None` by default (without an API key the challenge is still met). **Step 4:** PASS. **Step 5:** commit `feat(summary): add template summary guarded against invented figures`.

### Task 7: CLI, README and acceptance (SPEC 5, 6)
**Files:** Create `triage/cli.py`, `triage/__main__.py`, `README.md`, `tests/test_cli.py`.
**Interfaces:** Consumes everything above. Produces `main(argv: list[str] | None = None) -> int`. Commands: `python -m triage ingest FILE`, `python -m triage list FILE [--severity SEV1..4] [--service X] [--status S]`, `python -m triage show FILE ID`.
- [ ] **Step 1: tests (subprocess or `main()`):** `test_list_severity_sev1_only_sev1_including_resolved`; `test_list_severity_lowercase_accepted`; `test_invalid_severity_exits_2_with_message`; `test_missing_file_exits_2_with_message`; `test_empty_file_zero_incidents_exit_0`; `test_show_unknown_id_clear_error_exit_2`; `test_ingest_reports_350_read_0_degraded` and `..._13_read_13_degraded` with the malformed file; `test_show_rds_includes_alerts_reason_summary`.
- [ ] **Step 2:** FAIL. **Step 3:** `argparse` with subcommands; print a simple table (id, severity, status, services, count). README with: run `python -m triage list alerts.jsonl`, tests `python -m pytest`, and the rules summarized with a link to SPEC.md. **Step 4:** `python -m pytest -v` -> all PASS. **Step 5:** commit `feat(cli): add ingest, list and show commands with README`.

### Task 8: Challenge wrap-up
- [ ] Update `CLAUDE.md` (real stack and commands), create `AI_LOG.md` (3-5 moments), note start and finish times, export transcripts to `transcripts/`.
- [ ] Review the transcripts before committing them (they contain email and local paths; remove or mask). Keep the agent configuration used in `.claude/`.
- [ ] Open PR `feat/engine` -> `main` with a description: what it covers, decisions, SPEC assumptions, how to test. The agent never merges: the human approves and merges, and that stays as a PR event.
- [ ] Stretch only if time is left: `serve` with `http.server` and `POST /alerts` (live mode).

## Final verification
`python -m pytest -v` green. `python -m triage list alerts.jsonl` shows fewer than 60 incidents and an RDS SEV1. `python -m triage ingest alerts_malformed.jsonl` reports 13 degraded.

---

## Phase 2: HTTP API and Docker (SPEC 5.2-5.4)

**Goal:** Expose the same engine over HTTP: upload an alerts file, validate it and query the incidents it forms, packaged with Docker Compose.

**Architecture:** `api` (FastAPI) and `purge` sit on top of the unchanged pipeline. A session is one file per API key in `DATA_DIR`; incidents are never stored and every query rebuilds them. The design was settled in a question-by-question interview and written into the SPEC before any code.

**Tech Stack:** FastAPI + uvicorn (`requirements.txt`), pytest + httpx for tests (`requirements-dev.txt`), `python:3.13-slim` image.

**Branch:** `feat/api` from `main`. One commit per change, tests first.

### Global Constraints (Phase 2)
- Keys come from `API_KEYS`, at least **32** characters; the service refuses to start otherwise or without a writable `DATA_DIR`.
- `MAX_UPLOAD_BYTES` **5 MiB**, `MAX_ALERTS` **10000**, `problems` capped at **50**, session lifetime **24 h**, orphan temporary files **1 h**.
- Upload check order: 401, 415, 413 (bytes), 400, 422 (NUL), 413 (alerts), 422 (no JSON object).
- One error format `{"error", "detail"}`; no error or log echoes a key, a digest or client input.
- Deliberate debt: one file per key, no upload history, no pagination, no rate limit, TLS left to the platform, API supported on Linux only.

### Tasks (all done)
- [x] **T9 Spec first.** SPEC 2, 5.1-5.4 and criteria 7-21, reviewed twice before code (`b294cbc`, `3b8bbde`, `dc84115`); CLAUDE.md and README (`0450650`..`6803061`).
- [x] **T10 Reasons in ingest.** `Alert.reasons` with the fixed codes of SPEC 5.2; `read_alerts(f, ingest_time)` for an open file (`b3fac2a`, `07a72a1`).
- [x] **T11 Sessions.** `triage/sessions.py`: `digest`, `write_temp`, `commit`, `read`, `load`; upload time is the ingestion time (`2bccd1d`).
- [x] **T12 API.** `triage/api.py`: `load_settings`, `create_app`; `GET /health`, `POST /alerts`, `GET /incidents`, `/incidents/counts`, `/incidents/{id}` (`3e303fe`, `d479f2c`, `6dd4f0b`, `d896595`).
- [x] **T13 Purge.** `python -m triage.purge` (`1e1261b`).
- [x] **T14 Docker.** `Dockerfile`, `docker-compose.yml` (services `api`, `purge`, `cli` profile), `.env.example` (`de7427e`, `6f831c9`, `8eb5237`).
- [x] **T15 Review fixes.** Line-count DoS, lone surrogates, temp-file leak, purge by name, trailing slash, filter order, log content (`0d91238`, `aae6fdb`, `109c1f3`, `f6d9efb`, `09c7571`).
- [x] **T16 Docs on demand.** `ENABLE_DOCS=1` serves `/docs` and `/openapi.json` (`7ec9028`, `0419350`, `7c2ca86`, `0c10f4e`).

### Verification (Phase 2)
- `python -m pytest`: 215 passed.
- Compose stack built and exercised by the reviewer session, not by the implementing agent: `api` healthy, `purge` running, non-root user, read-only root, upload of `alerts.jsonl` reporting 350/0/87/241, `docker compose run --rm cli list /app/alerts.jsonl`.
- Not covered by automated tests: SPEC 5.4 (needs Docker).

### Open items
- Human: merge the PR (the agent never merges), and rebase after PR #2 if the README conflicts.
- No startup log line when the docs are enabled; the stat-then-unlink gap in purge is not locked; a pre-existing root-owned volume is not repaired.

---

## Phase 3: MCP server (SPEC 5.5)

**Goal:** Let Claude query the incidents of an alerts file through a local MCP server (issue #5).

**Architecture:** `mcp_server` sits on the unchanged pipeline and is started by a fourth CLI subcommand. The filter, the serializers and the ingest report move from `api` to `views` (no FastAPI, no SDK), so the CLI, the API and the MCP server share one contract. The design was settled in a question-by-question interview, written as a PRD (issue #5) and into the SPEC before any code.

**Tech Stack:** official `mcp` SDK 2.4.1 (`requirements-mcp.txt`, included by `requirements-dev.txt`). Its API was read from the installed package, not from memory: v2 renamed `FastMCP` to `MCPServer`.

**Branch:** `feat/mcp` from `main`. One commit per change.

### Global Constraints (Phase 3)
- stdio only; the path is fixed at start; one snapshot per process; three read-only tools.
- Tool results have exactly the shapes of SPEC 5.2; errors are tool errors with fixed texts.
- `mcp` is imported only inside the `mcp` subcommand; `ingest`, `list` and `show` run without it.
- Every alert-derived string is untrusted data; severity, status, reason and summary come only from the engine.

### Tasks
- [x] **T17 Spec first.** SPEC 5.5 and criteria 22-27.
- [x] **T18 Dependency.** `requirements-mcp.txt` with `mcp==2.4.1`, included by `requirements-dev.txt`.
- [x] **T19 Shared views.** `triage/views.py`: `SEVERITIES`, `STATUSES`, `select(incidents, severity, service, status)`, `brief`, `detail`, `report`; `api` and `cli` use them. The existing API and CLI tests pass unchanged.
- [x] **T20 Server.** `triage/mcp_server.py`: `build_server(path) -> MCPServer` with `list_incidents`, `get_incident`, `ingest_stats`. Tests in `tests/test_mcp.py` drive it through the SDK's in-process client (criteria 22-26).
- [x] **T21 CLI entry.** `python -m triage mcp FILE`; exit 2 for an unreadable file or a missing package (criterion 27).
- [x] **T22 Registration and docs.** `.mcp.json`, README, CLAUDE.md.

### Verification (Phase 3)
- `python -m pytest`: 232 passed (218 before this phase; the API and CLI tests pass unchanged after the `views` refactor).
- Manual: `python -m triage mcp alerts.jsonl` started as a real process by the SDK's stdio client: protocol `2026-07-28`, three tools, `ingest_stats` 350/0/87/241, `list_incidents(severity=sev1)` gives INC-030 with 54 alerts, `get_incident(INC-999)` is a tool error.
- The command of `.mcp.json` launched as written by the SDK's stdio client: with the environment on `PATH` it serves the three tools; without it, it exits with code 2 asking for `requirements-mcp.txt`.
- Not verified: the server inside Claude Code itself (the implementing agent cannot attach a server to its own session).
