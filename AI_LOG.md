# AI_LOG

Draft written by Claude from the session; the owner (Angel) must review it and adjust it in their own words.

**Start:** 2026-12-03 20:20  |  **Finish:** 2026-12-04 00:10 (local time, 3 h 50 min)

## 1. The spec's numeric criterion was unreachable
SPEC.md promised "fewer than 60 incidents" for 350 alerts. That number was Claude's estimate, not a measurement. With the spec's own rules the result is 87 incidents: 66 are loose `node` notices that rule 4.2(a) deliberately does not group. Decision: the rules win over the estimate, so the criterion became "fewer than 20 SEV1-SEV3 incidents" (measured: 15) and was recorded in the ledger and in the commit. Cost: the spec was edited before Angel reviewed it.

## 2. The spec contradicted itself on dedup
4.1 said two identical alerts 31 min apart are "two occurrences of the same incident" with a 30 min window. Claude flagged it when delivering the plan. It was resolved in code: an incident joins by (service, host, check) while less than 60 min pass between alerts (the `stale` rule), and the normalized message only counts collapsed duplicates.

## 3. Dataset: a first version that was not realistic, and a wrong epoch
The first version mixed malformed lines into the main file and used toy names. Angel asked for 350 more realistic, complete lines; the malformed ones moved to `alerts_malformed.jsonl`. On review, the sample epoch landed in 2025 instead of 2026; it was fixed to 1796115600.

## 4. A bug only the real dataset caught
`_root_tuple` did `DEPENDENCIES[o]` on services that are not keys of the map and raised `KeyError`. The synthetic tests did not see it; a test over `alerts.jsonl` caught it (10 red tests). Fix: `.get(o, ())`. Separately, a summary test used services (`rds`, `pay`) that are not in the cascade map, so that failure was the fixture's, not the code's.

## 5. The plan had no runtime gates
A review with the agentic SDLC skill found an empty `.claude/settings.json`, a personal token with broad scopes and the "do not merge" rule only as text. A global deny was added and it was verified that `git push --force --dry-run origin main` is blocked before it runs. Still pending: a fine-grained token limited to this repo.

## 6. The API passed its own tests and still had two serious bugs
Claude wrote the API test-first and reported 190 green tests. A second session reviewing the branch measured two failures the tests never looked for: a 5 MiB upload of two-byte lines took 11 s to be rejected and blocked the whole service, because the alert limit was checked after parsing; and one alert with an escaped lone surrogate made every query of that session answer 500. Both were fixed with a failing test first, but the fix changed the upload check order that the spec had already fixed, so the spec was edited again after approval.

## 7. Claude reported Docker work it could not run
The Dockerfile and the compose file were committed after only `docker compose config` passed: the Docker daemon was not running, so no image was built. Claude said so each time instead of claiming it worked. The stack was first built and exercised by the reviewer session, at Angel's request; that is the only verification of the containers.

## 8. The first API spec had 15 problems before any code existed
Claude wrote the API section of the spec after a question-by-question interview and committed it as ready. A second session reviewing it found 15 issues. The worst: incidents are rebuilt on every query, and an alert without a timestamp took "now" as its time, so the same incident would show different dates on each request. Others were a file of garbage lines producing over 100000 incidents, a purge that could delete a file uploaded a moment earlier, and unspecified handling of an empty key list. A second review round found nine more. All were settled in the spec before implementation, which is why the spec has three commits before the first line of API code.

## 9. One commit broke the test-first rule
The project rule is a failing test before the code. For the API settings (`3e303fe`) Claude wrote the code and its tests in the same step and only ran them once both existed, so nobody saw those tests fail. Claude reported it instead of hiding it; the tests were not rewritten. Every other API commit had its tests fail first.

## 10. A helper script corrupted the code it was writing
Claude edited `ingest.py` through a shell script, and the shell turned the two characters `\n` inside a string into a real line break. The file no longer parsed and the whole suite failed to load (6 collection errors). It was the second time in the project: an earlier script had turned a regex `\b` into a backspace character. The fix was to make such edits with the file-editing tool and to scan for control characters before each commit.

## 11. The MCP interview ran against a stale branch
The session started in the main clone, which was still on `feat/engine`, already merged. Claude explored that checkout and asked eight design questions on the premise that there was "no HTTP API and no persistence", while `main` already had the API, sessions and Docker (PRs #3 and #4). It noticed only when it listed the pull requests to propose a branch. Three decisions (data source, snapshot, transport) had to be reopened, and one recommendation changed for the better: the "truncate and clean the message" work already existed in ingest. Lesson: `git fetch` and compare with `origin/main` before the first question, not before the first commit.

## 12. Two things about the SDK that Claude did not know
Claude recommended a hand-written JSON-RPC server; Angel chose the official SDK. Its version 2 is not the one Claude remembered: `FastMCP` is gone (`MCPServer`), and model fields are snake_case. Claude read the installed package instead of writing from memory, and still got one thing wrong: tools annotated `-> dict` returned no structured result, so 9 of the first 12 tests failed until the annotation became `dict[str, Any]`. A second surprise came from the tests themselves: blocking `mcp` in `sys.modules` to simulate a missing package passed alone and failed in the full suite, because an earlier test had already imported the submodules.

## 13. The spec promised more than the code does about injection
The first version of criterion 25 said planted text "appears only in its own fields". That is true for `message` and false for `service` and `check`, which the summary template names. The test had been written to avoid asserting it. A review before the pull request caught both; the criterion and the test now state the real behaviour, and the spec lists what the cleaning does not remove. Same review: the shipped `.mcp.json` had never been run as written. Its bare `python` has no `mcp` package on this machine unless the environment is active; Claude switched to `.venv/Scripts/python`, launched it, and it failed (Windows resolves a relative command against the client's directory). It went back to `python` with the requirement written down, and that form was launched and answered.

**MCP phase (2026-12-24):** start and finish times to be filled in by Angel; the PRD is issue #5.

## Pull requests
All work reached `main` through pull requests opened by Claude and merged by Angel; the agent never merges.

| PR | Title | Branch |
|---|---|---|
| [#1](https://github.com/angel-jadan/incident-triage-copilot/pull/1) | feat: add incident triage CLI | `feat/engine` |
| [#2](https://github.com/angel-jadan/incident-triage-copilot/pull/2) | fix: use singular forms for counts of one in output | `feat/engine` |
| [#3](https://github.com/angel-jadan/incident-triage-copilot/pull/3) | feat(api): add HTTP API, 24 h sessions and Docker Compose | `feat/api` |
| [#4](https://github.com/angel-jadan/incident-triage-copilot/pull/4) | docs(ai-log): add API-phase moments, times and the PR list | `feat/api` |
| [#6](https://github.com/angel-jadan/incident-triage-copilot/pull/6) | feat(mcp): add a local MCP server so Claude can query incidents | `feat/mcp` |
