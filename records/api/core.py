"""The one NinjaAPI instance: bearer auth, the error handlers and the documented schema."""

import hashlib
import hmac
import logging

from django.core.exceptions import PermissionDenied, SuspiciousOperation
from django.db import OperationalError
from django.http import Http404, HttpRequest
from django.utils import timezone
from ninja import NinjaAPI
from ninja.errors import AuthenticationError, HttpError
from ninja.errors import ValidationError as NinjaValidationError
from ninja.schema import NinjaGenerateJsonSchema
from ninja.security import HttpBearer
from pydantic.json_schema import models_json_schema

from records import models as M
from records import registries as R
from records import schedule as S

from .contract import (
    CONTRACT_VERSION,
    DELETE_CONFLICTS,
    STATUS_CODES,
    Problem,
    error_response,
    is_transient,
)
from .schemas import ErrorOut

logger = logging.getLogger("django")

_DOCUMENTED_ERRORS = {status: message for status, (_, message) in STATUS_CODES.items()}
_DELETE_CONFLICT_TEXT = "Conflict. A delete answers " + ", ".join(
    f"`{code}`" for code in DELETE_CONFLICTS
)
# What a refusal says about one field. The two shape tells shipped first; the rest name the
# kind of mistake so a client can retry the right half of a body.
_TELLS = {
    "missing": "required",
    "extra_forbidden": "unknown",
    "date_from_datetime_inexact": "precision",
    "date_parsing": "format",
    "date_from_datetime_parsing": "format",
    "datetime_parsing": "format",
    "timezone_aware": "timezone",
    "string_pattern_mismatch": "format",
    "enum": "member",
    "literal_error": "member",
    "union_tag_invalid": "member",
    "union_tag_not_found": "required",
    "less_than": "range",
    "less_than_equal": "range",
    "greater_than": "range",
    "greater_than_equal": "range",
    "multiple_of": "range",
    "string_too_long": "too_long",
    "string_too_short": "too_short",
    "too_short": "too_short",
    "value_error": "invalid",
}


def _tell(error):
    """One field's refusal in a word: a tell, or pydantic's own type."""
    kind = error.get("type")
    if kind in _TELLS:
        return _TELLS[kind]
    if kind and (kind.endswith("_type") or kind.endswith("_parsing")):
        return "type"
    return kind


def _mark_collections(schema):
    """Every paged collection's list operation carries `x-collection`, so no client infers it.

    A path whose GET answers a `Page_` schema is a collection list; `writable` says whether a
    POST on the same path writes it. The extension rides on the GET operation, so the path
    item's keys stay verbs only. Item routes and `/validate` probes carry nothing.
    """
    for path, item in schema["paths"].items():
        operation = item.get("get")
        if operation is None or "{" in path:
            continue
        response = operation.get("responses", {}).get(200, {})
        ref = (
            response.get("content", {})
            .get("application/json", {})
            .get("schema", {})
            .get("$ref", "")
        )
        if ref.rsplit("/", 1)[-1].startswith("Page_"):
            operation["x-collection"] = {
                "name": path.rstrip("/").rsplit("/", 1)[-1],
                "writable": "post" in item,
            }


def _document_error_responses(schema):
    """Every operation answers the error shape, except a 401 where there is no token to send."""
    refs, definitions = models_json_schema(
        [(ErrorOut, "serialization")],
        ref_template="#/components/schemas/{model}",
        schema_generator=NinjaGenerateJsonSchema,
    )
    schema["components"]["schemas"].update(definitions.get("$defs", {}))
    content = {"application/json": {"schema": refs[(ErrorOut, "serialization")]}}
    for methods in schema["paths"].values():
        for verb, operation in methods.items():
            statuses = dict(_DOCUMENTED_ERRORS)
            if verb == "delete":
                statuses[409] = _DELETE_CONFLICT_TEXT
            if "security" not in operation:
                statuses.pop(401, None)
            responses = operation.setdefault("responses", {})
            for status, description in statuses.items():
                responses.setdefault(status, {"description": description, "content": content})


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
            schema = super().get_openapi_schema(path_prefix=key)
            _document_error_responses(schema)
            _mark_collections(schema)
            self._schemas[key] = schema
        return self._schemas[key]


api = HealthInfoAPI(
    title="healthinfo",
    version=CONTRACT_VERSION,
    description="One household's authored health records. Bearer token, owner-scoped.",
    urls_namespace="api",
    auth=Bearer(),
)


def _handle_problem(request, exc: Problem):
    return error_response(exc.status, exc.code, exc.message, exc.details, exc.allowed)


def _handle_validation(request, exc: NinjaValidationError):
    details = []
    tells = {"required": [], "unknown": []}
    fields = {}
    for error in exc.errors:
        # Pydantic prefixes the source and the parameter name; the client needs the field.
        parts = [str(part) for part in error.get("loc", ())]
        while parts and parts[0] in ("body", "payload", "query", "path", "header"):
            parts.pop(0)
        # A tagged union names the member it picked; the body picked it, so it is not the field.
        parts = [part for part in parts if part not in R.SCHEDULE_TYPE]
        # A missing or malformed body names no field of its own, so it names the body.
        name = ".".join(parts) or "body"
        if name not in details:
            details.append(name)
        # The error type says what went wrong with that field: left out, never declared, of the
        # wrong JSON type, not a member, at the wrong precision, or the wrong kind of value.
        # The value it carried stays out.
        tell = _tell(error)
        if tell is not None and name not in fields:
            fields[name] = tell
        if tell in tells and name not in tells[tell]:
            tells[tell].append(name)
    return error_response(
        422,
        "validation_error",
        "Some fields are invalid.",
        details or None,
        required=tells["required"] or None,
        unknown=tells["unknown"] or None,
        fields=fields or None,
    )


def _handle_authentication(request, exc: AuthenticationError):
    return error_response(401, *STATUS_CODES[401])


def _handle_http_error(request, exc: HttpError):
    code, message = STATUS_CODES.get(exc.status_code, ("error", str(exc)))
    return error_response(exc.status_code, code, message)


def _handle_404(request, exc: Http404):
    return error_response(404, *STATUS_CODES[404])


def _handle_permission(request, exc: PermissionDenied):
    return error_response(403, *STATUS_CODES[403])


def _handle_suspicious(request, exc: SuspiciousOperation):
    return error_response(400, *STATUS_CODES[400])


def _handle_operational(request, exc: OperationalError):
    if is_transient(exc):
        logger.warning("Transient database failure: %s", exc)
        return error_response(503, *STATUS_CODES[503])
    logger.exception("Unexpected database error", exc_info=exc)
    return error_response(500, *STATUS_CODES[500])


def _handle_unexpected(request, exc: Exception):
    # No traceback, no value and no path: the client only learns that it failed.
    logger.exception("Unhandled API error", exc_info=exc)
    return error_response(500, *STATUS_CODES[500])


api.add_exception_handler(Problem, _handle_problem)
api.add_exception_handler(NinjaValidationError, _handle_validation)
api.add_exception_handler(AuthenticationError, _handle_authentication)
api.add_exception_handler(HttpError, _handle_http_error)
api.add_exception_handler(Http404, _handle_404)
api.add_exception_handler(PermissionDenied, _handle_permission)
api.add_exception_handler(SuspiciousOperation, _handle_suspicious)
api.add_exception_handler(OperationalError, _handle_operational)
api.add_exception_handler(Exception, _handle_unexpected)
