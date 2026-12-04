# Incident Triage Copilot

Turns an alert stream (`alerts.jsonl`) into deduplicated, grouped incidents with a SEV1-SEV4 severity and a reason. Python 3.13: the engine and the CLI use only the standard library; the HTTP API adds FastAPI and uvicorn (pytest and httpx for tests). The full rules and the API contract are in [SPEC.md](SPEC.md) and the plan in [PLAN.md](PLAN.md).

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
SEV3 incident INC-013 (stale): 14 alerts on 1 hosts in cdn-edge between 06:30 and 07:35 UTC (65 min). Checks: cache_hit_ratio. Why SEV3: warnings sustained for 65 min across 14 alerts.
  2026-12-01 06:30:48 warning  cdn-edge edge-lax-07 cache_hit_ratio: Cache hit ratio 54.2% below threshold 60%
  ...
```
`ID` is the `INC-nnn` shown by `list`. Ids are assigned by first alert and stay the same for the same input, whatever the line order.

### Exit codes
| Code | Meaning |
|---|---|
| `0` | Success (including an empty file: `0 incidents`). |
| `2` | Usage or input error: unreadable file, unknown incident id, or an invalid option value such as `--severity SEV9`. The message goes to stderr. |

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
The summary is a deterministic template. `summarize(incident, llm=...)` accepts an LLM, but the CLI does not wire one yet (it does not read `ANTHROPIC_API_KEY`). There is no HTTP API.
