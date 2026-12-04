"""HTTP API over the same engine as the CLI (SPEC 5.2)."""
import logging
import os
from dataclasses import dataclass

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from . import sessions

log = logging.getLogger("triage.api")

SAMPLE_KEY = "demo-key-local-only-0123456789abcdef"  # public, local demo only; must equal .env.example
MIN_KEY_LENGTH = 32


@dataclass(frozen=True)
class Settings:
    key_digests: tuple[str, ...]  # never the keys themselves
    max_upload_bytes: int = 5 * 1024 * 1024
    max_alerts: int = 10000
    data_dir: str = "/data"
    sample_key_active: bool = False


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
    )


class ApiError(Exception):
    def __init__(self, status: int, code: str, detail: str):
        self.status, self.code, self.detail = status, code, detail


def _error(status: int, code: str, detail: str) -> JSONResponse:
    return JSONResponse({"error": code, "detail": detail}, status_code=status)


_HTTP_CODES = {404: ("not_found", "no such route"), 405: ("method_not_allowed", "method not allowed for this route")}


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or load_settings(os.environ)
    if settings.sample_key_active:
        log.warning("the public sample API key is active: use it only for the local demo")
    app = FastAPI(title="Incident Triage Copilot", docs_url=None, redoc_url=None, openapi_url=None)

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
        log.exception("unhandled error")
        return _error(500, "internal_error", "internal error")

    @app.get("/health")
    async def health():
        return {"status": "ok"}

    return app
