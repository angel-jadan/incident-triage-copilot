"""HTTP API over the same engine as the CLI (SPEC 5.2)."""
from dataclasses import dataclass

from . import sessions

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
