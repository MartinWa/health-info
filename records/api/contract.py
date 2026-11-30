"""The versioned constants, the envelope and the one error shape the API answers with."""

from django.utils import timezone

from records import registries as R

CONTRACT_VERSION = "1.0"
MAX_RANGE_DAYS = 1830
DEFAULT_RANGE_DAYS = 30


class Problem(Exception):
    """An API failure: status, stable code, and a detail list that never holds a value."""

    def __init__(self, status: int, code: str, message: str, details: list | None = None):
        self.status = status
        self.code = code
        self.message = message
        self.details = details or []
        super().__init__(message)


def invalid_field(path: str, message: str, code: str = "invalid") -> Problem:
    return Problem(422, code, message, [{"path": path, "message": message}])


def _safe_error(error) -> str:
    if error.code in R.SAFE_MESSAGES:
        return R.SAFE_MESSAGES[error.code]
    return "; ".join(str(message) for message in error.messages)


def invalid(exc) -> Problem:
    """Django's field errors become 422 details; the messages never carry a value."""
    if hasattr(exc, "error_dict"):
        details = [
            {"path": "" if field == "__all__" else field, "message": _safe_error(error)}
            for field, errors in exc.error_dict.items()
            for error in errors
        ]
    else:
        details = [{"path": "", "message": _safe_error(error)} for error in exc.error_list]
    return Problem(422, "invalid", "Some fields are invalid.", details)


def envelope() -> dict:
    return {
        "contract_version": CONTRACT_VERSION,
        "generated_at": timezone.now(),
        "registry_version": R.REGISTRY_VERSION,
    }
