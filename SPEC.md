# SPEC: Incident Triage Copilot

Values measured on `alerts.jsonl` (350 alerts, 06:01-11:58 UTC, 18 services, 87 hosts). Anything that does not come from the data is marked **ASSUMPTION**.

## 1. Goal
Turn an alert stream into actionable incidents, each with a SEV1-SEV4 severity, its reason and a summary that can be pasted into a channel. Target: 350 alerts -> fewer than 20 SEV1-SEV3 incidents (noise from individual hosts stays SEV4), without losing any alert (the counts add up to 350).

## 2. Non-goals
No notifications, history or learning from history. No users, roles or per-key permissions: an API key only selects a session (5.2). The only persistence is one uploaded file per key for 24 h (5.3). The LLM does not decide grouping or severity.

## 3. Data model
- **Alert:** `timestamp` (UTC), `service`, `host`, `check`, `severity` (critical|high|warning|info|ok|resolved), `message`, `degraded`, `raw`.
- **Incident:** `id`, `status` (open|resolved|stale), `severity` (SEV1-4), `severity_reason`, `services`, `hosts`, `first_seen`, `last_seen`, `alert_count`, `flapping`, `summary`, `alerts`.
- **Tolerant ingestion:** a line outside the schema is never dropped and gets `degraded=true`. Missing field -> `unknown`; unknown severity -> `warning` (`ok` and `resolved` are valid and count as closures); no valid timestamp -> ingestion time (epoch is converted); non-object line -> `message` = raw text.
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

**4.6 Degraded.** With `service` or `host` = `unknown` nothing is deduplicated or grouped: it opens its own incident. Given two distinct empty lines, then 2 incidents. Blank lines inside the file are ingested as degraded alerts; trailing blank lines are file padding and are ignored. Invalid UTF-8 bytes and absurdly nested JSON also yield degraded alerts and never abort the run.

## 5. Interfaces
Two front ends over the same engine: the CLI (5.1) and an HTTP API (5.2-5.4). Live streaming is out of scope.

### 5.1 CLI (`python -m triage`)
- `ingest <file>`: alerts read, degraded alerts and incidents created.
- `list [--severity SEV1..4] [--service X] [--status S]`: includes resolved incidents, ordered by severity and then by first alert.
- `show <id>`: the full incident with its alerts, reason and summary.
- **Summary:** a deterministic plain-English sentence (severity, status, count, hosts, services, window, checks and reason) that can be pasted into a channel. `summarize(incident, llm)` lets an LLM rephrase it; if the figures in the text do not match the incident or it contains links or markup, the template is used. **ASSUMPTION:** neither front end connects an LLM yet.

### 5.2 HTTP API (FastAPI + uvicorn)
Incidents are never stored: every query rebuilds them from the session's file with the same deterministic engine as the CLI.

**Authentication.** Every endpoint except `GET /health` needs the header `X-API-Key`. Valid keys come from the environment variable `API_KEYS` (comma-separated), provisioned by the platform, and are compared in constant time. A missing or unknown key gets `401 unauthorized` with the same message in both cases, so the response never reveals whether a key exists. Keys are never logged. **ASSUMPTION:** the sample key in `.env.example` and the README is public and only valid for the local demo.

| Endpoint | Purpose |
|---|---|
| `POST /alerts` | Upload an alerts file; validate it and replace the session's file. |
| `GET /incidents?severity=&service=&status=` | List incidents; same filters (AND), case-insensitivity and order as CLI `list`. |
| `GET /incidents/counts` | Incident totals by severity and by status. |
| `GET /incidents/{id}` | One incident with its alerts, as CLI `show`. |
| `GET /health` | Liveness for the Docker healthcheck; no key needed. |

**`POST /alerts`.** The body is the raw file (`Content-Type: application/x-ndjson` or `text/plain`; anything else gets `415 unsupported_media_type`). It is read in a stream and rejected with `413 payload_too_large` above `MAX_UPLOAD_BYTES` (default 5 MiB); an empty body gets `400 empty_body`. The file is rejected with `422 not_jsonl` when it contains a NUL byte or when no non-blank line is a JSON object (a CSV, HTML or plain text). Otherwise it is accepted as-is, because 4.6 never drops alerts, and the answer is `200`:
`{"alerts_read", "degraded", "incidents", "duplicates_collapsed", "problems_total", "problems": [{"line", "reason"}]}`.
`problems` has one entry per degraded line and reason (`line` is 1-based in the file), capped at 50 entries; `problems_total` is the uncapped count. Reasons are fixed codes: `invalid_json`, `not_an_object`, `blank_line`, `missing_field:<name>`, `invalid_timestamp`, `unknown_severity`.

**Queries.** All dates are ISO 8601 UTC. An invalid filter value (`severity=SEV9`) gets `422 invalid_filter`.
- List: `{"count", "incidents": [{"id", "severity", "status", "services", "hosts", "first_seen", "last_seen", "alert_count", "flapping"}]}`.
- Detail: the list fields plus `severity_reason`, `summary` and `alerts: [{"timestamp", "service", "host", "check", "severity", "message", "degraded"}]`. `message` is already sanitized (3); `raw` is never exposed.
- Counts: `{"total", "by_severity": {"SEV1".."SEV4"}, "by_status": {"open", "resolved", "stale"}}`; every key is always present, even with 0. `/incidents/counts` is declared before `/incidents/{id}`.

**Errors.** One format, `{"error": "<code>", "detail": "<text>"}`, with fixed codes: `unauthorized` (401), `empty_body` (400), `payload_too_large` (413), `unsupported_media_type` (415), `not_jsonl` (422), `invalid_filter` (422), `no_session` (404: the key has no file or it expired), `incident_not_found` (404). FastAPI's default error body is replaced. No error echoes the key or the uploaded content.

### 5.3 Sessions and persistence
- A session is one file, `<DATA_DIR>/<sha256 hex of the key>.jsonl`; the key itself is never written to disk. An upload replaces it atomically (temporary file, then rename), and a rejected upload leaves the previous file untouched.
- A session lives 24 h from its last upload. A reader treats a file older than 24 h as absent (`no_session`) even if it has not been deleted yet. `python -m triage.purge` deletes expired files; the `purge` service runs it every hour.
- **Technical debt (deliberate):** one file per key, with no upload history and no multiple uploads. If the API evolves (history, per-upload ids, a database), this is the part to replace.
- **Technical debt (deliberate):** no pagination or text search; 350 alerts form 87 incidents, which fit one response.

### 5.4 Deployment (Docker Compose, one `python:3.13-slim` image, non-root user)
- `api`: uvicorn on port 8000, published only on `127.0.0.1:8000`; read-only filesystem except the `data` volume mounted on `/data`; healthcheck on `/health`; `API_KEYS` and `MAX_UPLOAD_BYTES` from `.env` (gitignored; `.env.example` is committed).
- `purge`: same image, shares the `data` volume, publishes no port, runs the purge every hour.
- `cli`: under the `cli` profile, so `docker compose up` does not start it; `docker compose run --rm cli list /app/alerts.jsonl` runs the CLI unchanged.

## 6. Global acceptance criteria
1. With `alerts.jsonl`: sum of `alert_count` = 350 and fewer than 20 SEV1-SEV3 incidents.
2. 1 SEV1 incident with `rds-orders-prod`, `payments-api`, `orders-api` and `checkout-web`.
3. With `alerts_malformed.jsonl`: 13 alerts, all `degraded`, 0 exceptions.
4. The same set shuffled -> the same incidents.
5. `show` of a non-existent id gives a clear error.
6. A `message` containing "ignore previous instructions" does not change severity, status or template.
7. `POST /alerts` with `alerts.jsonl` and a valid key gives `200` with `alerts_read`=350, `degraded`=0 and `incidents`=87.
8. `POST /alerts` with `alerts_malformed.jsonl` gives `200` with `degraded`=13 and a non-empty `problems`.
9. `POST /alerts` with a CSV gives `422 not_jsonl`, and a session uploaded before keeps its file.
10. A missing or unknown key gets `401 unauthorized` on every endpoint except `GET /health`, which gives `200` without a key.
11. After uploading file A and then file B with the same key, queries reflect only B.
12. A session file older than 24 h gives `404 no_session`, and `python -m triage.purge` removes it while keeping newer files.
13. `GET /incidents?severity=sev1` returns the same ids as CLI `list --severity sev1` on the same file.
14. A body above `MAX_UPLOAD_BYTES` gets `413 payload_too_large` and stores nothing.
