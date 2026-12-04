"""HTTP API over the same engine as the CLI (SPEC 5.2)."""
import hmac
import logging
import os
import time
from dataclasses import dataclass

from fastapi import Depends, FastAPI, Request, Security
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import APIKeyHeader
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException

from . import sessions
from .engine import build_incidents
from .models import Incident
from .summary import summarize

log = logging.getLogger("triage.api")

SEVERITIES = ("SEV1", "SEV2", "SEV3", "SEV4")
STATUSES = ("open", "resolved", "stale")

MEDIA_TYPES = ("application/x-ndjson", "text/plain")
MAX_PROBLEMS = 50
# auto_error=False: a missing key must reach session() and get the common 401, not FastAPI's own error.
_KEY_HEADER = APIKeyHeader(name="X-API-Key", auto_error=False)
# The upload reads the raw body from the request, so the schema has to be told what that body is.
_UPLOAD_BODY = {"requestBody": {"required": True, "content": {
    m: {"schema": {"type": "string", "description": "alerts file, one JSON object per line"}} for m in MEDIA_TYPES}}}
_NOT_OBJECT = (("blank_line",), ("invalid_json",), ("not_an_object",))  # reasons of a line that is no JSON object

SAMPLE_KEY = "demo-key-local-only-0123456789abcdef"  # public, local demo only; must equal .env.example
MIN_KEY_LENGTH = 32


@dataclass(frozen=True)
class Settings:
    key_digests: tuple[str, ...]  # never the keys themselves
    max_upload_bytes: int = 5 * 1024 * 1024
    max_alerts: int = 10000
    data_dir: str = "/data"
    sample_key_active: bool = False
    enable_docs: bool = False  # /docs and /openapi.json show the schema without a key, so they are opt-in


def _positive(env, name: str, default: int) -> int:
    try:
        value = int(env.get(name, default))
    except ValueError:
        value = 0
    if value <= 0:
        raise ValueError(f"{name} must be a positive integer")
    return value


def load_settings(env) -> Settings:
    """Fail closed: no usable key means no service. Error messages never contain a key."""
    keys = [k.strip() for k in env.get("API_KEYS", "").split(",")]
    if not all(keys):
        raise ValueError("API_KEYS is required and must not contain empty entries")
    if any(len(k) < MIN_KEY_LENGTH for k in keys):
        raise ValueError(f"every key in API_KEYS must have at least {MIN_KEY_LENGTH} characters")
    return Settings(
        key_digests=tuple(sessions.digest(k) for k in keys),
        max_upload_bytes=_positive(env, "MAX_UPLOAD_BYTES", 5 * 1024 * 1024),
        max_alerts=_positive(env, "MAX_ALERTS", 10000),
        data_dir=env.get("DATA_DIR", "/data"),
        sample_key_active=SAMPLE_KEY in keys,
        enable_docs=env.get("ENABLE_DOCS") == "1",
    )


class ApiError(Exception):
    def __init__(self, status: int, code: str, detail: str):
        self.status, self.code, self.detail = status, code, detail


def _error(status: int, code: str, detail: str) -> JSONResponse:
    return JSONResponse({"error": code, "detail": detail}, status_code=status)


_HTTP_CODES = {404: ("not_found", "no such route"), 405: ("method_not_allowed", "method not allowed for this route")}


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or load_settings(os.environ)
    if not os.path.isdir(settings.data_dir) or not os.access(settings.data_dir, os.W_OK):
        raise ValueError("DATA_DIR must be an existing writable directory")
    if settings.sample_key_active:
        log.warning("the public sample API key is active: use it only for the local demo")
    docs = settings.enable_docs
    app = FastAPI(title="Incident Triage Copilot", docs_url="/docs" if docs else None, redoc_url=None,
                  openapi_url="/openapi.json" if docs else None)
    app.router.redirect_slashes = False  # "/incidents/" is not_found, never a redirect outside the error format

    # One error format for every failure, FastAPI's own included; details never echo client input.
    @app.exception_handler(ApiError)
    async def _api_error(request: Request, e: ApiError):
        return _error(e.status, e.code, e.detail)

    @app.exception_handler(HTTPException)
    async def _http_error(request: Request, e: HTTPException):
        code, detail = _HTTP_CODES.get(e.status_code, ("invalid_request", "malformed request"))
        return _error(e.status_code, code, detail)

    @app.exception_handler(RequestValidationError)
    async def _validation_error(request: Request, e: RequestValidationError):
        return _error(422, "invalid_request", "malformed request")

    @app.exception_handler(Exception)
    async def _internal_error(request: Request, e: Exception):
        # Only the type: a message or traceback can carry a session digest or client input.
        log.error("unhandled error: %s", type(e).__name__)
        return _error(500, "internal_error", "internal error")

    def session(x_api_key: str | None = Security(_KEY_HEADER)) -> str:
        """The caller's session digest, or 401. Every configured key is compared, with no early exit."""
        given = sessions.digest(x_api_key or "")
        known = False
        for d in settings.key_digests:
            known |= hmac.compare_digest(d, given)
        if not x_api_key or not known:
            raise ApiError(401, "unauthorized", "missing or invalid API key")
        return given

    @app.get("/health")
    async def health():
        return {"status": "ok"}

    @app.post("/alerts", openapi_extra=_UPLOAD_BODY)
    async def upload(request: Request, digest: str = Depends(session)):
        # SPEC 5.2 check order: 401 (above, before the body is read), 415, 413, 400, 422 (NUL), 413 (MAX_ALERTS), 422.
        media = request.headers.get("content-type", "").split(";")[0].strip().lower()
        encoding = request.headers.get("content-encoding", "").strip().lower()
        if media not in MEDIA_TYPES or encoding not in ("", "identity"):  # a body is never decompressed
            raise ApiError(415, "unsupported_media_type", "send application/x-ndjson or text/plain, not encoded")
        too_large = ApiError(413, "payload_too_large", "the body exceeds MAX_UPLOAD_BYTES")
        length = request.headers.get("content-length", "")
        if length.isdigit() and int(length) > settings.max_upload_bytes:
            raise too_large
        body = bytearray()
        async for chunk in request.stream():  # count real bytes: a chunked body declares no length
            body += chunk
            if len(body) > settings.max_upload_bytes:
                raise too_large
        if not body.strip():
            raise ApiError(400, "empty_body", "the body is empty")
        not_jsonl = ApiError(422, "not_jsonl", "the body is not a JSON Lines file")
        if 0 in body:  # a NUL byte means binary content
            raise not_jsonl
        body = bytes(body)
        # Counted on the raw bytes, before anything is parsed or written: millions of tiny lines must
        # cost one scan, not one Alert each.
        if _count_lines(body) > settings.max_alerts:
            raise ApiError(413, "payload_too_large", "the file has more alerts than MAX_ALERTS")
        return await run_in_threadpool(store, digest, body, not_jsonl)  # parsing must not block the event loop

    def store(digest: str, body: bytes, not_jsonl: ApiError) -> dict:
        temp = sessions.write_temp(settings.data_dir, digest, body, time.time())
        try:
            alerts = sessions.read(temp)  # parsed exactly as every later query will parse it
            if all(a.reasons[:1] in _NOT_OBJECT for a in alerts):
                raise not_jsonl
            incidents = build_incidents(alerts)
            sessions.commit(temp, settings.data_dir, digest)
        finally:
            temp.unlink(missing_ok=True)  # a rejected upload leaves nothing behind
        return _report(alerts, incidents)

    def incidents_of(digest: str = Depends(session)) -> list[Incident]:
        """Incidents are never stored: each query rebuilds them from the session file."""
        alerts = sessions.load(settings.data_dir, digest, time.time())
        if alerts is None:
            raise ApiError(404, "no_session", "no alerts file for this key, or it expired")
        return build_incidents(alerts)

    # Sync handlers run in the thread pool, so rebuilding incidents does not block the event loop.
    @app.get("/incidents")
    def list_incidents(severity: str = "", service: str = "", status: str = "", digest: str = Depends(session)):
        severity = severity.upper()
        if severity and severity not in SEVERITIES:  # a bad filter is 422 whether or not a session exists
            raise ApiError(422, "invalid_filter", "severity must be one of SEV1, SEV2, SEV3, SEV4")
        if status and status not in STATUSES:
            raise ApiError(422, "invalid_filter", "status must be one of open, resolved, stale")
        incidents = incidents_of(digest)
        shown = [i for i in incidents if (not severity or i.severity == severity)
                 and (not service or service.lower() in i.services)
                 and (not status or i.status == status)]
        shown.sort(key=lambda i: (i.severity, i.first_seen))  # same order as CLI list
        return {"count": len(shown), "incidents": [_brief(i) for i in shown]}

    @app.get("/incidents/counts")  # declared before /incidents/{id} so "counts" is never read as an id
    def counts(incidents: list[Incident] = Depends(incidents_of)):
        return {
            "total": len(incidents),
            "by_severity": {s: sum(i.severity == s for i in incidents) for s in SEVERITIES},
            "by_status": {s: sum(i.status == s for i in incidents) for s in STATUSES},
        }

    @app.get("/incidents/{incident_id}")
    def detail(incident_id: str, incidents: list[Incident] = Depends(incidents_of)):
        inc = next((i for i in incidents if i.id == incident_id.upper()), None)
        if inc is None:
            raise ApiError(404, "incident_not_found", "no incident with that id in this session")
        alerts = sorted(inc.alerts, key=lambda a: (a.timestamp, a.seq))
        return {
            **_brief(inc),
            "severity_reason": inc.severity_reason,
            "summary": summarize(inc),
            # message is already sanitized by ingest; raw is deliberately left out
            "alerts": [{"timestamp": a.timestamp.isoformat(), "service": a.service, "host": a.host, "check": a.check,
                        "severity": a.severity, "message": a.message, "degraded": a.degraded} for a in alerts],
        }

    return app


def _brief(i: Incident) -> dict:
    return {"id": i.id, "severity": i.severity, "status": i.status, "services": i.services, "hosts": i.hosts,
            "first_seen": i.first_seen.isoformat(), "last_seen": i.last_seen.isoformat(),
            "alert_count": i.alert_count, "flapping": i.flapping}


def _count_lines(body: bytes) -> int:
    """Lines the parser will see: any newline style, trailing blank lines dropped (never fewer than it reads)."""
    return body.replace(b"\r\n", b"\n").replace(b"\r", b"\n").rstrip().count(b"\n") + 1


def _report(alerts, incidents) -> dict:
    problems = [{"line": a.seq + 1, "reason": r} for a in alerts for r in a.reasons]
    return {
        "alerts_read": len(alerts),
        "degraded": sum(a.degraded for a in alerts),
        "incidents": len(incidents),
        "duplicates_collapsed": sum(i.duplicates for i in incidents),
        "problems_total": len(problems),
        "problems": problems[:MAX_PROBLEMS],
    }
