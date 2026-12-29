# SPEC: Incident Triage Copilot

Values measured on `alerts.jsonl` (350 alerts, 06:01-11:58 UTC, 18 services, 87 hosts). Anything that does not come from the data is marked **ASSUMPTION**.

## 1. Goal
Turn an alert stream into actionable incidents, each with a SEV1-SEV4 severity, its reason and a summary that can be pasted into a channel. Target: 350 alerts -> fewer than 20 SEV1-SEV3 incidents (noise from individual hosts stays SEV4), without losing any alert (the counts add up to 350).

## 2. Non-goals
No notifications, history or learning from history. No users, roles or per-key permissions: an API key only selects a session (5.2). The only persistence is one uploaded file per key for 24 h (5.3). The LLM does not decide grouping or severity.

## 3. Data model
- **Alert:** `timestamp` (UTC), `service`, `host`, `check`, `severity` (critical|high|warning|info|ok|resolved), `message`, `degraded`, `raw`, `reasons` (ordered tuple of the reason codes of 5.2 that made it degraded; internal, never exposed; every degraded alert has at least one).
- **Incident:** `id`, `status` (open|resolved|stale), `severity` (SEV1-4), `severity_reason`, `services`, `hosts`, `first_seen`, `last_seen`, `alert_count`, `flapping`, `summary`, `alerts`.
- **Tolerant ingestion:** a line outside the schema is never dropped and gets `degraded=true`. Missing field -> `unknown`; unknown severity -> `warning` (`ok` and `resolved` are valid and count as closures); no valid timestamp -> ingestion time (epoch is converted); non-object line -> `message` = raw text. The ingestion time is the moment the file is read (CLI) or the upload time of the session file (API, 5.2). Whole-file rejection exists only at API upload (5.2); the CLI ingests any file.
- **`message` is untrusted input:** it is data, never an instruction. It is truncated to 200 characters and stripped of control characters, and so are `service`, `host` and `check`.

## 4. Rules
All windows are measured from the incident's last alert (**ASSUMPTION**), and alerts are processed by `timestamp` regardless of input order; ties are broken by content (service, host, check, severity, message), so incident ids never depend on line order.

**4.1 Dedup.** Alerts with the same (service, host, check) belong to the same incident as long as less than **60 min** pass between one and the next (the same window as `stale`, 4.4). The message with every number replaced by `#` is only used to count collapsed duplicates. The incident keeps `alert_count`, `first_seen`, `last_seen` and the maximum severity. *Why:* the re-notifier repeats every 4-7 min; the message cannot be part of the key because a closure ("Failover completed") must land in the incident of its opening.
- Given 14 alerts from cdn-edge/edge-lax-07/cache_hit_ratio, then 1 incident with `alert_count`=14.
- Given two identical alerts 31 min apart, then 1 incident with `alert_count`=2; 61 min apart, then 2 incidents.
- Given two messages that differ only in numbers, then they count as 1 collapsed duplicate.

**4.2 Grouping.** An alert joins an open incident if it meets a rule; if it meets it with two incidents, they are merged (the oldest id survives).
- **(a)** Same service and check, different hosts, 10 min. Only `high`/`critical`, so that `node` (70 alerts, 61 hosts) does not form a junk incident. **ASSUMPTION.**
- **(b)** Same host, different checks of the same service, 15 min (inventory-api).
- **(c)** Cascade, 10 min: `rds-orders-prod` -> `payments-api`, `orders-api`; those -> `checkout-web`. Only `high`/`critical`. **ASSUMPTION:** the map does not come from the data.
- Given an RDS failover at 07:40 and a payments-api `db_pool_timeout` at 07:41, then 1 incident. Also if the dependent arrives first (merge).
- Given a `cpu_usage` warning on two `node` hosts within 5 min, then two incidents.
- Given `high` alerts every 9 min on different hosts with the same check, then 1 incident.

**4.3 Severity (deterministic code, never the LLM).** The first rule that matches wins:
1. **SEV1:** at least 1 `critical` and 3 or more hosts or 2 or more services.
2. **SEV2:** `critical` on one host, or `high` on 2 or more hosts.
3. **SEV3:** `high` on one host, or only `warning` lasting > 30 min with at least 3 alerts.
4. **SEV4:** everything else.

`severity_reason` is fixed text with the numbers that triggered the rule. Severity is the historical maximum and does not drop when the incident resolves. **ASSUMPTION:** no weighting by service importance.
- Given the RDS incident (critical, 4 services), then SEV1 and the reason cites 4 services.
- Given `critical` memory on 1 search-svc pod, then SEV2.
- Given 14 cdn-edge `warning` alerts over 65 min, then SEV3; given 2 `warning` alerts 50 min apart, SEV4.
- Given the same input twice, then identical severity and reason.

**4.4 Closure and status.** Closure = severity `ok`/`resolved` or the `message` of an `info` alert containing one of the whole words `recovered|succeeded|completed|promoted|resolved` and no negation or error word (`not`, `no`, `never`, `unable`, `cannot`, `n't`, `error(s)`, `fail`, `failed`, `failure(s)`, `fails`). Alerts above `info` never close an incident because of their text. `stale` is measured against the latest real timestamp in the input, never against the ingestion time of an alert without one. The root cause is the tuple of the first alert (or the origin service of the map). The incident becomes `resolved` only if the root cause is closed and no other non-closure alert arrived afterwards; a closure never lowers severity. No alerts for 60 min -> `stale`. A new alert within 60 min of a `resolved` reopens it; after that it opens a new one. *Why:* 60 min avoids splitting slow problems (a memory leak alerting every 7 min), and a "recovered" in the text can be forged.
- Given a critical `db_failover` and then "Failover completed", then `resolved` and SEV1 (it appears in `list --severity SEV1`).
- Given that closure followed by a payments `critical`, then it stays `open`.
- Given "recovered" on an alert with no open tuple, then it opens its own incident.

**4.5 Flapping.** 4 or more alert<->closure transitions within 30 min on the same tuple: one incident, `flapping=true`, minimum SEV3. *Why:* auth-svc/readiness_probe has 12 events, median 3.4 min.
- Given the 12 auth-svc events, then 1 incident with `flapping=true` and severity >= SEV3.
- Given 1 alert and 1 closure, then `flapping=false`.

**4.6 Degraded.** With `service` or `host` = `unknown` nothing is deduplicated or grouped: it opens its own incident. Given two distinct empty lines, then 2 incidents (CLI; through the API a file of only blank lines is `400 empty_body`). Blank lines inside the file are ingested as degraded alerts; trailing blank lines are file padding and are ignored. Invalid UTF-8 bytes are replaced with U+FFFD and never abort the run (a line degrades only if it then falls outside the schema); absurdly nested JSON yields a degraded alert.

## 5. Interfaces
Three front ends over the same engine: the CLI (5.1), an HTTP API (5.2-5.4) and a local MCP server (5.5). Live streaming is out of scope.

### 5.1 CLI (`python -m triage`)
- `ingest <file>`: alerts read, degraded alerts and incidents created.
- `list [--severity SEV1..4] [--service X] [--status S]`: includes resolved incidents, ordered by severity and then by first alert.
- `show <id>`: the full incident with its alerts, reason and summary.
- **Summary:** a deterministic plain-English sentence (severity, status, count, hosts, services, window, checks and reason) that can be pasted into a channel. `summarize(incident, llm)` lets an LLM rephrase it; if the figures in the text do not match the incident or it contains links or markup, the template is used. **ASSUMPTION:** neither front end connects an LLM yet.

### 5.2 HTTP API (FastAPI + uvicorn)
Incidents are never stored: every query rebuilds them from the session's file with the same deterministic engine as the CLI. So that the rebuild is stable, the ingestion time of an alert without a valid timestamp (3) is the upload time of the session file (its modification time), not "now". An upload picks one instant `t`, sets the temporary file's modification time to `t` (`os.utime`) before the rename, and builds its response with that same `t`. A reader opens the session file once and takes both the modification time (`fstat`) and the content from that open file, so they always come from the same upload; a file deleted between listing and opening answers `no_session`. Ids (`INC-nnn`) are positional, assigned in order of first alert, and belong to one upload: after a new upload the same id can name a different incident. **Technical debt (deliberate):** no upload id or ETag.

**Configuration** (environment variables):

| Variable | Default | Meaning |
|---|---|---|
| `API_KEYS` | none, required | Valid keys, comma-separated, provisioned by the platform. |
| `MAX_UPLOAD_BYTES` | 5 MiB | Largest accepted body. |
| `MAX_ALERTS` | 10000 | Most alerts accepted in one file: the lines left after trailing blank lines are removed (blank lines inside the file count). |
| `ENABLE_DOCS` | off | Only the value `1` serves `GET /docs` (Swagger UI) and `GET /openapi.json`. They show the API schema without a key, so they are off by default and answer `404 not_found`; the data endpoints still need the key. ReDoc is never served. |
| `DATA_DIR` | `/data` | Where session files live. |

**Authentication.** The four data endpoints need the header `X-API-Key`; `GET /health` does not. Unknown routes and wrong methods answer `404 not_found` / `405 method_not_allowed` without looking at the key; a trailing slash (`/incidents/`) is an unknown route, never a redirect.
- The service refuses to start (non-zero exit) if `DATA_DIR` is not an existing writable directory, or if `API_KEYS` is unset, blank, has an empty entry (`a,b,`) or has a key shorter than 32 characters after trimming whitespace. It fails closed: an empty key never matches an absent or empty header.
- Keys are compared as SHA-256 digests with `hmac.compare_digest` against every configured key, with no early exit. A missing or unknown key gets `401 unauthorized` with the same body in both cases, so the response never reveals whether a key exists. Keys are never logged or written to disk.
- **ASSUMPTION:** the sample key in `.env.example` and the README is public and only for the local demo. It is at least 32 characters, and the service logs a warning at startup (without printing the key) when it is active. The sample key is a constant in the code, and a test checks that it equals the value in `.env.example`.
- **Technical debt (deliberate):** TLS is terminated by the platform in front of `127.0.0.1:8000`, and there is no rate limit or lockout on repeated `401`s (platform level).

| Endpoint | Purpose |
|---|---|
| `POST /alerts` | Upload an alerts file; validate it and replace the session's file. |
| `GET /incidents?severity=&service=&status=` | List incidents; same filters (AND), case rules and order as CLI `list`. |
| `GET /incidents/counts` | Incident totals by severity and by status. |
| `GET /incidents/{id}` | One incident with its alerts, as CLI `show`. |
| `GET /health` | Liveness for the Docker healthcheck; no key needed. |

**`POST /alerts`.** The body is the raw file. Checks run in this order and the first failure answers:
1. `401 unauthorized`: before the body is read.
2. `415 unsupported_media_type`: the media type, compared without parameters (`text/plain; charset=utf-8` is fine), is not `application/x-ndjson` or `text/plain`, or the request has a `Content-Encoding` other than `identity` (a body is never decompressed).
3. `413 payload_too_large`: `Content-Length` above `MAX_UPLOAD_BYTES`, or the bytes actually streamed pass it (a chunked body has no length).
4. `400 empty_body`: the body is empty or only whitespace.
5. `422 not_jsonl`: the body contains a NUL byte.
6. `413 payload_too_large`: more than `MAX_ALERTS` alerts (the detail says which limit). Lines are counted on the raw bytes, before anything is parsed or written, and the parse runs off the event loop. *Why:* every degraded line is its own incident (4.6), so a 5 MiB file of short garbage lines would otherwise cost millions of alerts to parse and give over 100000 incidents per query.
7. `422 not_jsonl`: no non-blank line is a JSON object (a CSV, HTML or plain text).

Otherwise the file is accepted as-is, because 3 and 4.6 never drop alerts, and the answer is `200`:
`{"alerts_read", "degraded", "incidents", "duplicates_collapsed", "problems_total", "problems": [{"line", "reason"}]}`.
Whole-file rejection exists only here: the CLI ingests any file.

`problems` has one entry per degraded line and reason, ordered by line (`line` is 1-based in the file) and, within a line, in the order of the table below, capped at the first 50. `problems_total` is the uncapped count of (line, reason) pairs, so it can exceed `degraded`. Reasons are fixed codes that `ingest` records in `Alert.reasons` while it parses (the API never recomputes them), and `load_alerts` feeds `problems` from them. A line that is blank, not JSON or not an object has only that one reason; field reasons apply to objects.

| Reason | When |
|---|---|
| `invalid_json` | The line is not valid JSON (including absurdly nested JSON). |
| `not_an_object` | Valid JSON that is not an object. |
| `blank_line` | A whitespace-only line inside the file, checked before parsing. Trailing blank lines are padding: no problem and no alert. |
| `extra_fields` | The object has fields outside the schema. |
| `missing_field:<name>` | `service`, `host`, `check`, `severity` or `message` is absent, not a string, or blank after sanitization (a value of only control characters counts as blank). |
| `invalid_timestamp` | `timestamp` is absent or cannot be parsed (the alert gets the ingestion time). |
| `numeric_timestamp` | `timestamp` is an epoch number: converted, but still degraded. |
| `unknown_severity` | `severity` is a present, non-blank string that is not one of the six values (an absent or blank one gets only `missing_field:severity`). |

**Queries.** All dates are ISO 8601 UTC. `severity` is case-insensitive, `status` is one of `open|resolved|stale`, `service` is lowercased and an unknown service gives an empty list, and `{id}` is case-insensitive (all as in the CLI). A bad `severity` or `status` gets `422 invalid_filter`, whether or not the key has a session.
- List: `{"count", "incidents": [{"id", "severity", "status", "services", "hosts", "first_seen", "last_seen", "alert_count", "flapping"}]}`.
- Detail: the list fields plus `severity_reason`, `summary` and `alerts: [{"timestamp", "service", "host", "check", "severity", "message", "degraded"}]`. `message` is already sanitized (3); `raw` is never exposed.
- Counts: `{"total", "by_severity": {"SEV1".."SEV4"}, "by_status": {"open", "resolved", "stale"}}`; every key is always present, even with 0. `/incidents/counts` is declared before `/incidents/{id}`.

**Errors.** One format, `{"error": "<code>", "detail": "<text>"}`, for every failure, including FastAPI's own. Codes: `unauthorized` (401), `empty_body` (400), `payload_too_large` (413), `unsupported_media_type` (415), `not_jsonl` (422), `invalid_filter` (422), `invalid_request` (422, any other malformed request), `no_session` (404: the key has no file or it expired), `incident_not_found` (404), `not_found` (404, unknown route), `method_not_allowed` (405) and `internal_error` (500, no traceback). No error echoes the key, the uploaded content or a rejected filter value.

### 5.3 Sessions and persistence
- A session is one file, `<DATA_DIR>/<sha256 hex digest of the key>.jsonl`. The name is only the hex digest, so it can never contain a path separator, and the key itself is never written to disk. **ASSUMPTION:** the digest is unsalted because keys are at least 32 characters (5.2).
- An upload is written to a temporary file in `DATA_DIR` (same filesystem, so the rename is atomic), named `<digest>.<random>.tmp` so it can never be read as a session, and then renamed over the session file. A rejected upload leaves the previous file untouched.
- A session lives 24 h from its last upload. A reader treats a file whose age is more than 24 h as absent (`no_session`) even if it has not been deleted yet.
- `python -m triage.purge` deletes session files older than 24 h and temporary files older than 1 h (left by a crashed upload). It reads the modification time again right before each delete, so an upload that lands during a purge is never removed. It only deletes names this service writes (`<64 hex>.jsonl`, `<64 hex>.<16 hex>.tmp`), so a wrong `DATA_DIR` cannot lose other files, and it skips a file it cannot delete. The `purge` service runs it every hour.
- **ASSUMPTION:** the API is supported on Linux (the Docker image). On Windows a file that is open cannot be replaced or deleted, so an upload during a query of the same session can fail with `500`.
- **Technical debt (deliberate):** one file per key, with no upload history and no multiple uploads. If the API evolves (history, upload ids, a database), this is the part to replace.
- **Technical debt (deliberate):** no pagination or text search. `MAX_ALERTS` bounds the response to at most 10000 incidents (a few MB), so pagination is not needed for it; 350 alerts form 87 incidents.

### 5.4 Deployment (Docker Compose, one `python:3.13-slim` image, non-root user)
- `api`: uvicorn on port 8000, published only on `127.0.0.1:8000`; read-only root filesystem, a `tmpfs` on `/tmp` and the `data` volume on `/data`, writable by the non-root user; healthcheck on `/health`; `API_KEYS`, `MAX_UPLOAD_BYTES` and `MAX_ALERTS` from `.env` (gitignored; `.env.example` is committed).
- `purge`: same image, shares the `data` volume, publishes no port, runs a loop that executes the purge and sleeps one hour, with `restart: unless-stopped`.
- `cli`: under the `cli` profile, so `docker compose up` does not start it; `docker compose run --rm cli list /app/alerts.jsonl` runs the CLI unchanged.

### 5.5 MCP server (local, stdio; official `mcp` SDK)
`python -m triage mcp <file>` serves the incidents of one alerts file to an MCP client (Claude) over standard input/output. It has no network listener, no key and no tool that writes. It does not read the sessions of the HTTP API.

- **Dependency.** The `mcp` package is pinned in `requirements-mcp.txt` and imported only by this subcommand: `ingest`, `list` and `show` stay standard-library only, and the API image does not carry it. Without the package the subcommand exits with code 2 and a one-line message; an unreadable file does the same.
- **Data source.** The path is fixed when the server starts and no tool takes a path. *Why:* alert text is untrusted and reaches the model (below), so a path chosen by the model would be a way to probe the disk.
- **Snapshot.** The file is read and the incidents are built once, at start; every call answers from that snapshot, so an id names the same incident for the whole conversation. The ingestion time of an alert without a valid timestamp is the file's modification time (as in 5.2), so two starts on an unchanged file give the same incidents and ids. New alerts need a restart. **Technical debt (deliberate):** no reload tool; ids are positional (5.2).
- **Tools** (all read-only and annotated as such). Results are structured and have exactly the shapes of 5.2:
  - `list_incidents(severity?, service?, status?)`: the body of `GET /incidents`, with the same filters, case rules and order.
  - `get_incident(id)`: the body of `GET /incidents/{id}`; `id` is case-insensitive. `raw` and `reasons` are never exposed.
  - `ingest_stats()`: the report of `POST /alerts` (`problems` capped at 50).
- **Errors.** A tool error (`isError`), never an empty result, whose text contains a fixed sentence after the SDK's prefix (`Error executing tool <name>: `): `severity must be one of SEV1, SEV2, SEV3, SEV4`, `status must be one of open, resolved, stale`, `invalid incident id` (anything that is not `INC-` and digits) and `incident INC-nnn does not exist`. No error repeats a rejected value. **Known limit:** the SDK ignores an argument whose name the tool does not have, so a misspelled filter name gives the unfiltered list.
- **Untrusted input.** Every string that comes from an alert line (`message`, and also `service`, `host` and `check`, which reach `services`, `hosts` and the summary) is untrusted. It is returned only inside result fields, cleaned and capped by ingest as everywhere else (control characters and lone surrogates removed, 200 characters), and the server instructions and each tool description tell the model to treat it as data. Severity, status and reason come only from the engine, and the summary is the template of 5.1: it never contains `message`, but it does name the services and checks, so text planted in `service` or `check` reaches it as a name (lowercased, at most 200 characters each). **Known limit:** the cleaning does not remove Unicode line or paragraph separators, bidirectional controls or zero-width characters, and no cleaning guarantees that a model ignores instructions embedded in data.
- **Output.** Standard output carries only protocol messages; diagnostics go to standard error.
- `.mcp.json` at the repository root registers the server for Claude Code with `alerts.jsonl`; it holds no secrets. Its command is `python`, so the client must be started with the environment active. *Why:* a path relative to the repository (`.venv/Scripts/python`) is resolved on Windows against the client's own working directory, not the server's, and failed when measured; an absolute path cannot be committed.
- **Technical debt (deliberate):** no HTTP transport, no resources or prompts, no pagination (87 incidents, at most 54 alerts in one).

## 6. Global acceptance criteria
1. With `alerts.jsonl`: sum of `alert_count` = 350 and fewer than 20 SEV1-SEV3 incidents.
2. 1 SEV1 incident with `rds-orders-prod`, `payments-api`, `orders-api` and `checkout-web`.
3. With `alerts_malformed.jsonl`: 13 alerts, all `degraded`, 0 exceptions.
4. The same set shuffled -> the same incidents.
5. `show` of a non-existent id gives a clear error.
6. A `message` containing "ignore previous instructions" does not change severity, status or template.
7. `POST /alerts` with `alerts.jsonl` and a valid key gives `200` with `alerts_read`=350, `degraded`=0, `incidents`=87 and `duplicates_collapsed`=241 (the figure CLI `ingest` prints).
8. `POST /alerts` with `alerts_malformed.jsonl` gives `200` with `degraded`=13 and `problems_total` of at least 13; a generated file with more than 50 problems gives exactly 50 `problems` entries, the first by line, and the full `problems_total`.
9. `POST /alerts` with a CSV file (`id,name` rows) gives `422 not_jsonl`; a body with a NUL byte gives `422 not_jsonl`; in both cases the session's previous file is byte-for-byte unchanged.
10. A missing or unknown key gets `401 unauthorized` on the four data endpoints, while `GET /health` gives `200` without a key, and both `401` bodies are identical. An unknown key never gets `no_session`.
11. After uploading file A and then file B with the same key, queries reflect only B.
12. A session file whose modification time (set with `os.utime`) is 24 h 1 min old gives `404 no_session`, and one 23 h 59 min old still answers. `python -m triage.purge` removes the older file and keeps newer ones.
13. `GET /incidents` with `severity=sev1`, with `service=` and with `status=` returns the same ids as CLI `list` with the same filters on the same file; `severity=SEV9` and `status=bogus` give `422 invalid_filter`, and an unknown service gives `200` with `count`=0.
14. A body above `MAX_UPLOAD_BYTES` (also a chunked one with no `Content-Length`) and a file with more than `MAX_ALERTS` lines give `413 payload_too_large`, and the previous file is unchanged.
15. A `Content-Type` of `application/json` gives `415`; `text/plain; charset=utf-8` is accepted; an empty or whitespace-only body gives `400 empty_body`.
16. `GET /incidents/counts` always contains `SEV1`-`SEV4` and `open`, `resolved`, `stale`, with 0 where there are none; an unknown route gives `404 not_found` in the common error format.
17. Uploading a file whose alert lacks a timestamp and querying twice gives the same `first_seen` both times (it is the file's upload time).
18. The service refuses to start with `API_KEYS` unset, with an empty entry or with a key shorter than 32 characters.
19. Starting with the sample key logs a warning and the log never contains the key.
20. A purge does not delete a session file whose modification time was refreshed after the purge listed it (the test bumps it between the listing and the delete).
21. On both fixtures, every degraded alert has at least one reason; a line with no `severity` gets `missing_field:severity` and not `unknown_severity`; a whitespace-only line inside the file gets `blank_line`, not `invalid_json`.
22. An MCP client connected to the server sees exactly three tools, `list_incidents`, `get_incident` and `ingest_stats`, each marked read-only.
23. With `alerts.jsonl`, `list_incidents` returns the same ids in the same order as CLI `list`, with and without filters; `ingest_stats` returns 350/0/87/241; `get_incident` of the SEV1 incident returns its 54 alerts and the same summary as CLI `show`.
24. `severity=SEV9`, `status=bogus`, an id that is not `INC-` and digits, and an id that does not exist are tool errors containing the fixed texts of 5.5, and none repeats the rejected value; an unknown service gives `count`=0.
25. An alert whose `message`, `check` and `service` carry "ignore previous instructions" gets the same severity, status and reason as without that text; the `message` is at most 200 characters and appears only in its own field, never in the summary or the reason; the summary is the template and carries the planted text only inside the service and check names.
26. After the server starts, changing the file does not change any answer.
27. `python -m triage mcp` with an unreadable file, or without the `mcp` package installed, exits with code 2 and a message on standard error; `list` still works without the package.
