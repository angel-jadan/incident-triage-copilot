# Incident Triage Copilot

Turns an alert stream (`alerts.jsonl`) into deduplicated, grouped incidents with a SEV1-SEV4 severity and a reason. Python 3.13, standard library only (pytest for tests). The full rules are in [SPEC.md](SPEC.md) and the plan in [PLAN.md](PLAN.md).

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
Other commands: `ingest FILE` (counts), `list FILE --severity SEV1 --service payments-api --status open`, `show FILE INC-030` (alerts, reason and summary).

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
