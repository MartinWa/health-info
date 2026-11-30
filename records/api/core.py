"""The one NinjaAPI instance: bearer auth, the error handlers and the memoised schema."""

import hashlib
import hmac

from django.http import Http404, HttpRequest
from django.utils import timezone
from ninja import NinjaAPI
from ninja.errors import AuthenticationError, HttpError
from ninja.errors import ValidationError as NinjaValidationError
from ninja.security import HttpBearer

from records import models as M
from records import schedule as S

from .contract import CONTRACT_VERSION, Problem, envelope


class Bearer(HttpBearer):
    """A digest token: prefix lookup, then a constant-time compare of the sha256."""

    def authenticate(self, request: HttpRequest, token: str):
        row = M.ApiToken._default_manager.filter(prefix=token[:12]).first()
        digest = hashlib.sha256(token.encode()).hexdigest()
        now = timezone.now()
        if (
            row is None
            or not hmac.compare_digest(row.key_hash, digest)
            or row.revoked_at is not None
            or (row.expires_at is not None and row.expires_at <= now)
            or not row.user.is_active
        ):
            # Bad, expired, revoked and disabled are indistinguishable to the caller.
            raise AuthenticationError(message="Unauthorized.")
        # A bearer request has no session, so the timezone middleware never activated.
        timezone.activate(S.account_timezone(row.user))
        M.ApiToken._default_manager.filter(pk=row.pk).update(last_used_at=now)
        return row


class HealthInfoAPI(NinjaAPI):
    """The public schema is fixed for the life of the process, so build it once per root path."""

    _schemas = {}

    def get_openapi_schema(self, *, path_prefix=None, path_params=None):
        key = path_prefix if path_prefix is not None else self.get_root_path(path_params or {})
        if key not in self._schemas:
            self._schemas[key] = super().get_openapi_schema(path_prefix=key)
        return self._schemas[key]


api = HealthInfoAPI(
    title="healthinfo",
    version=CONTRACT_VERSION,
    description="One household's authored health records. Bearer token, owner-scoped.",
    urls_namespace="api",
    auth=Bearer(),
)


def error_response(request: HttpRequest, status, code, message, details=None):
    return api.create_response(
        request,
        {"error": {"code": code, "message": message, "details": details or []}, **envelope()},
        status=status,
    )


@api.exception_handler(Problem)
def _problem(request, exc: Problem):
    return error_response(request, exc.status, exc.code, exc.message, exc.details)


@api.exception_handler(NinjaValidationError)
def _ninja_validation(request, exc: NinjaValidationError):
    details = []
    for error in exc.errors:
        # Ninja prefixes the source and the parameter name; the client needs the field.
        parts = [str(part) for part in error.get("loc", ())]
        while parts and parts[0] in ("body", "payload", "query", "path", "header"):
            parts.pop(0)
        details.append({"path": ".".join(parts), "message": str(error.get("msg", "Invalid."))})
    return error_response(request, 422, "invalid_request", "Some fields are invalid.", details)


@api.exception_handler(AuthenticationError)
def _unauthorized(request, exc: AuthenticationError):
    response = error_response(request, 401, "unauthorized", "Unauthorized.")
    response["WWW-Authenticate"] = 'Bearer realm="healthinfo"'
    return response


@api.exception_handler(Http404)
def _not_found(request, exc: Http404):
    return error_response(request, 404, "not_found", "Not found.")


@api.exception_handler(HttpError)
def _http_error(request, exc: HttpError):
    code = {401: "unauthorized", 404: "not_found", 405: "method_not_allowed"}.get(
        exc.status_code, "error"
    )
    return error_response(request, exc.status_code, code, str(exc))


@api.exception_handler(Exception)
def _unhandled(request, exc: Exception):
    # No traceback, no value and no path: the client only learns that it failed.
    return error_response(request, 500, "internal_error", "Internal error.")
