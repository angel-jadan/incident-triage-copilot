# Incident Triage Copilot

Turns an alert stream (`alerts.jsonl`) into deduplicated, grouped incidents with a SEV1-SEV4 severity and a reason. Python 3.13: the engine and the CLI use only the standard library; the HTTP API adds FastAPI and uvicorn, and the MCP server adds the `mcp` SDK (pytest and httpx for tests). The full rules and the API contract are in [SPEC.md](SPEC.md) and the plan in [PLAN.md](PLAN.md).

## Install
```
python -m venv .venv
# activate the environment (see below), then:
python -m pip install -r requirements-dev.txt
```
Activate the environment (`.venv\Scripts\activate` on Windows, `source .venv/bin/activate` on Linux/macOS) and use `python` in the commands below.

## Run
```
python -m triage list alerts.jsonl
```

## Commands
```
python -m triage <command> FILE [options]
```
Every command reads one alerts file (JSON Lines, see [Input format](#input-format)) and rebuilds the incidents from scratch; nothing is stored between runs. Use `python -m triage <command> --help` for the built-in help.

### `ingest FILE`
Processes the file and prints how many alerts were read, how many were `degraded` (outside the schema), how many incidents they form and how many repeated alerts were collapsed into them.
```
$ python -m triage ingest alerts.jsonl
350 alerts read, 0 degraded, 87 incidents (241 duplicates collapsed)
$ python -m triage ingest alerts_malformed.jsonl
13 alerts read, 13 degraded, 13 incidents (0 duplicates collapsed)
```

### `list FILE [--severity SEV] [--service NAME] [--status STATUS]`
Lists incidents, most severe first and then by first alert. Resolved and stale incidents are included. Filters combine with AND; without filters every incident is listed.

| Option | Values | Notes |
|---|---|---|
| `--severity` | `SEV1`, `SEV2`, `SEV3`, `SEV4` | Case-insensitive (`sev1` works). |
| `--service` | any service name | Matches incidents that include that service (lowercase names). |
| `--status` | `open`, `resolved`, `stale` | See [Incident fields](#incident-fields). |

```
$ python -m triage list alerts.jsonl
INC-030  SEV1  stale     checkout-web,orders-api,payments-api,rds-orders-prod  (54 alerts)
INC-010  SEV2  stale     search-svc  (16 alerts)
...
87 incidents
$ python -m triage list alerts.jsonl --severity sev2 --status stale
INC-010  SEV2  stale     search-svc  (16 alerts)
INC-026  SEV2  stale     kafka  (8 alerts)
INC-053  SEV2  stale     web-frontend  (8 alerts)
3 incidents
```
Each line is `ID  SEVERITY  STATUS  SERVICES  (N alerts)`, with `FLAPPING` appended when the incident flaps.

### `show FILE ID`
Prints one incident: a plain-English summary you can paste into a channel (severity, status, alert and host counts, services, time window, checks and the reason for the severity), followed by every alert of the incident in time order.
```
$ python -m triage show alerts.jsonl INC-013
SEV3 incident INC-013 (stale): 14 alerts on 1 host in cdn-edge between 06:30 and 07:35 UTC (65 min). Checks: cache_hit_ratio. Why SEV3: warnings sustained for 65 min across 14 alerts.
  2026-12-01 06:30:48 warning  cdn-edge edge-lax-07 cache_hit_ratio: Cache hit ratio 54.2% below threshold 60%
  ...
```
`ID` is the `INC-nnn` shown by `list`. Ids are assigned by first alert and stay the same for the same input, whatever the line order.

### Exit codes
| Code | Meaning |
|---|---|
| `0` | Success (including an empty file: `0 incidents`). |
| `2` | Usage or input error: unreadable file, unknown incident id, an invalid option value such as `--severity SEV9`, or `mcp` without the `mcp` package installed. The message goes to stderr. |

## HTTP API (Docker)
The API receives an `alerts.jsonl`, validates it, and answers queries about the incidents it forms, with the same engine as the CLI.

### Run
```
cp .env.example .env
docker compose up --build
```
- `api`: `http://127.0.0.1:8000` (published only on localhost). `purge`: deletes sessions older than 24 h, every hour.
- The CLI in Docker: `docker compose run --rm cli list /app/alerts.jsonl`. On Git Bash for Windows prefix it with `MSYS_NO_PATHCONV=1`, or `/app/alerts.jsonl` is rewritten to a Windows path.
- `.env` is required: Compose stops with an error if it is missing. It holds `API_KEYS` (comma-separated, each at least 32 characters; the service refuses to start otherwise), `MAX_UPLOAD_BYTES` (default 5 MiB), `MAX_ALERTS` (default 10000) and `ENABLE_DOCS`.
- **Interactive docs.** Set `ENABLE_DOCS=1` in `.env` and run `docker compose up -d` again to get Swagger UI at `http://127.0.0.1:8000/docs` (use "Authorize" to enter the key). They are off by default because they show the API schema without a key.
- **Demo key.** `.env.example` ships a public key that only makes sense locally. Replace it in any other environment:
```
demo-key-local-only-0123456789abcdef
```

### Use
Every call except `GET /health` sends the key in `X-API-Key`. Upload a file (the raw body, not a form):
```
$ curl -s -X POST http://127.0.0.1:8000/alerts \
    -H "X-API-Key: demo-key-local-only-0123456789abcdef" \
    -H "Content-Type: application/x-ndjson" \
    --data-binary @alerts.jsonl
{"alerts_read":350,"degraded":0,"incidents":87,"duplicates_collapsed":241,"problems_total":0,"problems":[]}
```

| Endpoint | Returns |
|---|---|
| `POST /alerts` | The report above. Lines outside the schema are accepted as `degraded`; `problems` lists up to 50 of them as `{"line", "reason"}`. |
| `GET /incidents?severity=&service=&status=` | `{"count", "incidents": [...]}`, filtered like CLI `list` (`severity` case-insensitive, `status` is `open`, `resolved` or `stale`). |
| `GET /incidents/counts` | `{"total", "by_severity", "by_status"}`; every severity and status is always present, even with 0. |
| `GET /incidents/{id}` | The incident with `severity_reason`, `summary` and its `alerts`, like CLI `show`. |
| `GET /health` | Liveness; no key needed. |

```
curl -s -H "X-API-Key: demo-key-local-only-0123456789abcdef" "http://127.0.0.1:8000/incidents?severity=sev1"
```

### Rules
- **One file per key.** A new upload replaces the previous one, and the session lasts 24 h from the last upload; after that every query answers `404 no_session`. No history and no pagination (deliberate; see SPEC 5.3).
- **Rejected uploads** leave the previous file untouched: `401` (bad key), `415` (media type), `413` (over `MAX_UPLOAD_BYTES` or `MAX_ALERTS`), `400` (empty body) and `422 not_jsonl` (a NUL byte, or no line is a JSON object, as in a CSV).
- **Errors** always look like `{"error": "<code>", "detail": "<text>"}`; the codes are listed in SPEC 5.2.
- Incident ids (`INC-nnn`) belong to one upload: after a new upload the same id can name another incident.
- TLS and rate limiting are left to the platform in front of the service.
- The API is supported on Linux, which is what the Docker image runs. The CLI and the tests run on any platform.

## MCP server (Claude)
`python -m triage mcp FILE` lets Claude query the incidents of one alerts file. It is a local process that talks over standard input/output: no port, no key, nothing is written. It needs the `mcp` package (`python -m pip install -r requirements-mcp.txt`; `requirements-dev.txt` already includes it). The other commands do not.

### Run
The repository ships [.mcp.json](.mcp.json), which registers the server for Claude Code with `alerts.jsonl`. Its command is `python`, so start Claude Code in the repository root from a shell where the environment is active (otherwise the server exits asking for `requirements-mcp.txt`), approve the `incident-triage` server and ask, for example, "which incidents are SEV1?". To register it by hand, or with another file:
```
claude mcp add incident-triage -- python -m triage mcp alerts.jsonl
```
A client starts and stops the process itself; run alone, the command waits for protocol messages on standard input.

### Tools
All three are read-only and return the same JSON as the HTTP API.

| Tool | Returns |
|---|---|
| `list_incidents(severity?, service?, status?)` | `{"count", "incidents": [...]}`, filtered and ordered like CLI `list` (same as `GET /incidents`). |
| `get_incident(id)` | The incident with `severity_reason`, `summary` and its `alerts`, like CLI `show` (same as `GET /incidents/{id}`). `id` is case-insensitive. |
| `ingest_stats()` | Alerts read, degraded, incidents, duplicates collapsed and up to 50 `problems` (same as the `POST /alerts` report). |

### Rules
- **One file, read once.** The path is fixed when the server starts and no tool takes a path. The file is read at start and every answer comes from that snapshot, so an id names the same incident for the whole conversation. Restart the server to see new alerts.
- **Errors** are tool errors that contain a fixed text (`incident INC-999 does not exist`, `invalid incident id`, `severity must be one of ...`, `status must be one of ...`), never an empty result. An argument with an unknown name is ignored by the SDK, so a misspelled filter name returns the unfiltered list.
- **Alert text is untrusted.** `message`, `service`, `host` and `check` come from the monitored systems and reach the model. They are returned only as data fields, cleaned and capped as described in [Input format](#input-format), and the tool descriptions say so; severity, status and reason come only from the engine, and the summary never repeats `message` (it does name the services and checks). This lowers the risk of prompt injection and does not remove it: the cleaning keeps Unicode separators, bidirectional controls and zero-width characters, and no cleaning guarantees that a model ignores instructions inside data.

## Input format
One JSON object per line:
```json
{"timestamp": "2026-12-01T07:40:12Z", "service": "payments-api", "host": "payments-api-7d9f8b6c5-4xk2p", "check": "db_pool_timeout", "severity": "critical", "message": "Timed out acquiring connection from pool after 30s"}
```
- `severity` is one of `critical`, `high`, `warning`, `info`, `ok`, `resolved`. `service`, `host` and `check` are lowercased.
- Lines outside the schema are never dropped: they are ingested as `degraded` alerts. A missing field becomes `unknown`, an unknown severity becomes `warning`, a missing or invalid timestamp becomes the ingestion time, and a line that is not a JSON object keeps its raw text as the message. Blank lines inside the file are degraded alerts; blank lines at the end are ignored. Invalid UTF-8 and absurdly nested JSON are tolerated too.
- `message` is untrusted input: it is truncated to 200 characters and stripped of control characters (as are `service`, `host` and `check`), and the summary never repeats it.

## Incident fields
| Field | Meaning |
|---|---|
| severity | `SEV1` (most severe) to `SEV4`, from fixed rules over the alerts' severities, hosts and services, with the reason printed in the summary. Never decided by an LLM. |
| status | `open`: still receiving alerts. `resolved`: the root cause was closed by a recovery and nothing failed afterwards. `stale`: no alerts for 60 minutes, measured against the latest real timestamp in the file. |
| flapping | 4 or more alert/recovery transitions within 30 minutes on the same check. |
| alerts | Every alert in the incident; repeats of the same service, host and check join the same incident. |

The exact rules and their examples are in [SPEC.md](SPEC.md).

## Test
```
python -m pytest
```

## Data
`alerts.jsonl` (350 synthetic alerts) and `alerts_malformed.jsonl` (13 lines outside the schema, ingested as `degraded`). Regenerate them with `python scripts/gen_alerts.py`.

## Rules in one line
Dedup by (service, host, check) with a normalized message; grouping by service+check (high/critical, 10 min), host (15 min) and dependency cascade (10 min); severity from fixed rules, never from an LLM; closure by `ok`/`resolved` severity or recovery text; flapping at 4 transitions within 30 min. `message` is untrusted input.

## Current scope
The summary is a deterministic template. `summarize(incident, llm=...)` accepts an LLM, but the CLI does not wire one yet (it does not read `ANTHROPIC_API_KEY`). Neither the CLI, the API nor the MCP server wires an LLM. The MCP server is local (stdio) and read-only, with no reload and no HTTP transport (see SPEC 5.5). The HTTP API keeps one alerts file per key for 24 h, with no upload history and no pagination (see SPEC 5.3).
