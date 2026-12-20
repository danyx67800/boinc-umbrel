"""Input validation helpers. Never trust values coming from the browser."""

from __future__ import annotations

import ipaddress
import re
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from .errors import ApiError

_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]+\.[^@\s]{2,}$")
_WEAK_KEY_RE = re.compile(r"^[A-Za-z0-9_-]{8,128}$")
_BLOCKED_SUFFIXES = (
    ".local",
    ".localhost",
    ".internal",
    ".lan",
    ".home",
    ".home.arpa",
    ".localdomain",
    ".intranet",
)


def _invalid(field: str, reason: str) -> ApiError:
    return ApiError(
        422,
        "validation_error",
        f"Invalid value for {field}: {reason}",
        fields={field: reason},
    )


def clean_text(
    value: Any,
    field: str,
    *,
    min_len: int = 1,
    max_len: int = 500,
    allow_newlines: bool = False,
    required: bool = True,
) -> str:
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise _invalid(field, "not_a_string")
    text = value.strip()
    if not text and not required:
        return ""
    if len(text) < min_len:
        raise _invalid(field, "too_short")
    if len(text) > max_len:
        raise _invalid(field, "too_long")
    if _CONTROL_CHARS.search(text):
        raise _invalid(field, "control_characters")
    if not allow_newlines and ("\n" in text or "\r" in text):
        raise _invalid(field, "newlines_not_allowed")
    return text


def validate_email(value: Any) -> str:
    email = clean_text(value, "email", min_len=3, max_len=254).lower()
    if not _EMAIL_RE.match(email):
        raise _invalid("email", "invalid_email")
    return email


def validate_password(value: Any, field: str = "password") -> str:
    if not isinstance(value, str):
        raise _invalid(field, "not_a_string")
    if len(value) < 1:
        raise _invalid(field, "too_short")
    if len(value) > 256:
        raise _invalid(field, "too_long")
    return value


def validate_weak_key(value: Any) -> str:
    key = clean_text(value, "weak_key", min_len=8, max_len=128)
    if not _WEAK_KEY_RE.match(key):
        raise _invalid("weak_key", "invalid_weak_key")
    return key


def validate_int(
    value: Any,
    field: str,
    *,
    minimum: int,
    maximum: int,
) -> int:
    if isinstance(value, bool) or value is None:
        raise _invalid(field, "not_an_integer")
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise _invalid(field, "not_an_integer") from None
    if isinstance(value, float) and not value.is_integer():
        raise _invalid(field, "not_an_integer")
    if number < minimum or number > maximum:
        raise _invalid(field, "out_of_range")
    return number


def validate_float(
    value: Any,
    field: str,
    *,
    minimum: float,
    maximum: float,
) -> float:
    if isinstance(value, bool) or value is None:
        raise _invalid(field, "not_a_number")
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise _invalid(field, "not_a_number") from None
    if number != number or number in (float("inf"), float("-inf")):
        raise _invalid(field, "not_a_number")
    if number < minimum or number > maximum:
        raise _invalid(field, "out_of_range")
    return number


def validate_bool(value: Any, field: str) -> bool:
    if not isinstance(value, bool):
        raise _invalid(field, "not_a_boolean")
    return value


def canonicalize_url(raw: str) -> str:
    """Normalize a BOINC master URL similarly to BOINC's canonicalize_master_url."""
    url = (raw or "").strip()
    if not url:
        return ""
    if "://" not in url:
        url = "https://" + url
    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    if not host:
        return url
    try:
        port = parts.port
    except ValueError:
        return url
    if port and not ((scheme == "http" and port == 80) or (scheme == "https" and port == 443)):
        netloc = f"{host}:{port}"
    else:
        netloc = host
    path = parts.path or "/"
    if not path.endswith("/"):
        path += "/"
    return urlunsplit((scheme, netloc, path, "", ""))


def validate_project_url(value: Any) -> str:
    """Validate a project master URL. Only public HTTPS endpoints are accepted."""
    raw = clean_text(value, "project_url", min_len=8, max_len=500)
    if any(ch.isspace() for ch in raw):
        raise _invalid("project_url", "invalid_url")
    parts = urlsplit(raw)
    if parts.scheme.lower() != "https":
        raise _invalid("project_url", "https_required")
    if parts.username or parts.password:
        raise _invalid("project_url", "credentials_not_allowed")
    if parts.query or parts.fragment:
        raise _invalid("project_url", "query_not_allowed")
    host = (parts.hostname or "").lower().rstrip(".")
    if not host or len(host) > 253:
        raise _invalid("project_url", "invalid_host")
    try:
        port = parts.port
    except ValueError:
        raise _invalid("project_url", "invalid_port") from None
    if port is not None and port not in (443,) and not (1024 <= port <= 65535):
        raise _invalid("project_url", "invalid_port")
    try:
        ip = ipaddress.ip_address(host)
        if not ip.is_global:
            raise _invalid("project_url", "private_address")
    except ValueError:
        if host == "localhost" or host.endswith(_BLOCKED_SUFFIXES) or "." not in host:
            raise _invalid("project_url", "private_host")
    path = parts.path or "/"
    if not path.endswith("/"):
        path += "/"
    netloc = host if port in (None, 443) else f"{host}:{port}"
    return urlunsplit(("https", netloc, path, "", ""))


def validate_choice(value: Any, field: str, allowed: set) -> str:
    if not isinstance(value, str) or value not in allowed:
        raise _invalid(field, "invalid_choice")
    return value


def validate_time_of_day(value: Any, field: str) -> float:
    return validate_float(value, field, minimum=0.0, maximum=24.0)
