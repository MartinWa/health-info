"""The versioned constants, the envelope and the one error shape the API answers with."""

import json
from datetime import UTC, datetime

from django.core.exceptions import FieldDoesNotExist
from django.db import OperationalError
from django.http import HttpResponse

from records import registries as R

CONTRACT_VERSION = "1.0"
API_PREFIX = "/api/v1/"
MAX_LIMIT = 1000
DEFAULT_LIMIT = 50
MAX_OFFSET = 2**31 - 1
MAX_RANGE_DAYS = 1830
DEFAULT_RANGE_DAYS = 30

STATUS_CODES = {
    400: ("bad_request", "Bad request."),
    401: ("invalid_credentials", "A valid bearer token is required."),
    403: ("permission_denied", "Permission denied."),
    404: ("not_found", "Resource not found."),
    405: ("method_not_allowed", "Method not allowed."),
    409: ("conflict", "Conflict."),
    413: ("payload_too_large", "Request body too large."),
    415: ("unsupported_media_type", "Request body must be application/json."),
    422: ("validation_error", "Validation failed."),
    500: ("internal_error", "Internal server error."),
    503: ("service_unavailable", "Service temporarily unavailable."),
}

DELETE_CONFLICTS = {
    "has_corrections": "A correction replaces this row.",
    "in_use": "Another record refers to this one.",
    "undo_conflict": "Undoing this correction would clash with a later record.",
}

_TRANSIENT_SQLITE_ERRORS = frozenset({"SQLITE_BUSY", "SQLITE_LOCKED"})
_TRANSIENT_DB_MESSAGES = (
    "database is locked",
    "database table is locked",
    "database schema is locked",
)


def is_api_path(path: str) -> bool:
    return path == API_PREFIX.rstrip("/") or path.startswith(API_PREFIX)


class Problem(Exception):
    """An API failure: a status, a code from the table, and the parameters at fault."""

    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        details: list[str] | None = None,
        allowed: list[str] | None = None,
    ):
        self.status = status
        self.code = code
        self.message = message
        self.details = details
        self.allowed = allowed
        super().__init__(message)


def from_status(status: int, details: list[str] | None = None, message: str | None = None):
    """A Problem for an HTTP status, so no handler spells a code out on its own."""
    code, default_message = STATUS_CODES.get(status, ("error", "Request failed."))
    return Problem(status, code, message or default_message, details)


def invalid_field(
    path: str, message: str, details: list[str] | None = None, *, allowed: list[str] | None = None
) -> Problem:
    return Problem(422, "validation_error", message, details or [path], allowed)


def _safe_error(error) -> str:
    if error.code in R.SAFE_MESSAGES:
        return R.SAFE_MESSAGES[error.code]
    text = str(error.message)
    if text.startswith("Constraint ") and text.endswith(" is violated."):
        return R.SAFE_MESSAGES["invalid"]
    return "; ".join(str(message) for message in error.messages)


def _members(pairs, instance) -> list[str] | None:
    """The members of the one field a body got wrong, when that field declares them.

    Two refused fields cannot share one list without misattributing it, so a body that named
    members for both leaves `allowed` empty and `details` naming them.
    """
    named = {field for field, error in pairs if error.code == "invalid_choice"}
    if instance is None or len(named) != 1:
        return None
    try:
        choices = instance._meta.get_field(named.pop()).choices
    except FieldDoesNotExist:
        return None
    return [str(value) for value, _label in choices] if choices else None


def invalid(exc, *, instance=None) -> Problem:
    """Django's field errors become a 422 naming the fields; no message carries a value."""
    if hasattr(exc, "error_dict"):
        pairs = [
            ("" if field == "__all__" else field, error)
            for field, errors in exc.error_dict.items()
            for error in errors
        ]
    else:
        pairs = [("", error) for error in exc.error_list]
    details = []
    for field, _error in pairs:
        name = field or "non_field_errors"
        if name not in details:
            details.append(name)
    return Problem(
        422, "validation_error", _safe_error(pairs[0][1]), details, _members(pairs, instance)
    )


def utc_now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def envelope() -> dict:
    return {
        "contract_version": CONTRACT_VERSION,
        "generated_at": utc_now_iso(),
        "registry_version": R.REGISTRY_VERSION,
    }


def error_payload(
    code: str,
    message: str,
    details: list[str] | None = None,
    allowed: list[str] | None = None,
    required: list[str] | None = None,
    unknown: list[str] | None = None,
    fields: dict[str, str] | None = None,
) -> dict:
    return {
        **envelope(),
        "error": {
            "code": code,
            "message": message,
            "details": details,
            "allowed": allowed,
            "required": required,
            "unknown": unknown,
            "fields": fields,
        },
    }


def error_response(
    status: int,
    code: str,
    message: str,
    details: list[str] | None = None,
    allowed: list[str] | None = None,
    required: list[str] | None = None,
    unknown: list[str] | None = None,
    fields: dict[str, str] | None = None,
) -> HttpResponse:
    response = HttpResponse(
        json.dumps(error_payload(code, message, details, allowed, required, unknown, fields)),
        status=status,
        content_type="application/json",
    )
    if status == 401:
        response["WWW-Authenticate"] = 'Bearer realm="healthinfo"'
    return response


def is_transient_db_error(exc) -> bool:
    if getattr(exc.__cause__, "sqlite_errorname", None) in _TRANSIENT_SQLITE_ERRORS:
        return True
    message = str(exc).lower()
    return any(marker in message for marker in _TRANSIENT_DB_MESSAGES)


def is_transient(exc) -> bool:
    return isinstance(exc, OperationalError) and is_transient_db_error(exc)
