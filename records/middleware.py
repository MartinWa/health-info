"""Timezone activation and the API-only body limit, cache headers and JSON errors."""

import json
import logging
import time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.core.exceptions import RequestDataTooBig
from django.http import HttpResponse
from django.utils import timezone

from records.models import Person

API_BODY_LIMIT = 64 * 1024
CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
    "form-action 'self'; frame-ancestors 'none'; base-uri 'self'; object-src 'none'"
)
request_log = logging.getLogger("records.request")


def _loggable(text):
    """The path with its control characters escaped, so a decoded %0a cannot start a line."""
    return json.dumps(text, ensure_ascii=False)[1:-1]


class RequestLogMiddleware:
    """One line per request: method, path (never the query string), status and duration."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        started = time.monotonic()
        status = 500
        try:
            response = self.get_response(request)
            status = response.status_code
            return response
        finally:
            request_log.info(
                "%s %s %s %.1fms",
                request.method,
                _loggable(request.path),
                status,
                (time.monotonic() - started) * 1000,
            )


class ContentSecurityPolicyMiddleware:
    """The policy for every HTML answer, except the two public documents."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if request.path in _public_document_paths():
            # The swagger page carries an inline bootstrap script; script-src 'self' would
            # block it. Its assets themselves are local.
            return response
        if response.get("Content-Type", "").startswith(("text/html", "application/xhtml+xml")):
            response["Content-Security-Policy"] = CSP
        return response


class AccountTimezoneMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = request.user
        if user.is_authenticated:
            zone = Person.objects.filter(user=user).values_list("timezone", flat=True).first()
            try:
                timezone.activate(ZoneInfo(zone) if zone else timezone.get_default_timezone())
            except ZoneInfoNotFoundError, ValueError:
                timezone.activate(timezone.get_default_timezone())
        return self.get_response(request)


def _error(status, code, message):
    from records import api as A
    from records import registries as R

    body = {
        "error": {"code": code, "message": message, "details": []},
        "contract_version": A.CONTRACT_VERSION,
        "generated_at": timezone.now().isoformat(),
        "registry_version": R.REGISTRY_VERSION,
    }
    return HttpResponse(json.dumps(body), status=status, content_type="application/json")


def _public_document_paths():
    """The docs and the spec are public documents: no auth, no data, no per-request change."""
    from records.api import api

    return {f"/api/v1{api.openapi_url}", f"/api/v1{api.docs_url}"}


class ApiGuardMiddleware:
    """A 64 KiB body limit on /api/v1, no-store responses, and JSON 404/405 bodies.

    Django's own DATA_UPLOAD_MAX_MEMORY_SIZE is the 20 MiB UI limit, so the router
    enforces its own smaller one before the body is read.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if not request.path.startswith("/api/"):
            return self.get_response(request)
        length = request.META.get("CONTENT_LENGTH") or ""
        if length.isdigit() and int(length) > API_BODY_LIMIT:
            return _error(413, "payload_too_large", "Request body must be 64 KiB or less.")
        try:
            response = self.get_response(request)
        except RequestDataTooBig:
            return _error(413, "payload_too_large", "Request body must be 64 KiB or less.")
        if response.status_code in (404, 405) and not response.get("Content-Type", "").startswith(
            "application/json"
        ):
            allowed = response.get("Allow")
            response = _error(
                response.status_code,
                "not_found" if response.status_code == 404 else "method_not_allowed",
                "Not found." if response.status_code == 404 else "Method not allowed.",
            )
            if allowed:
                response["Allow"] = allowed
        # A Set-Cookie still lives in response.cookies until the response is rendered, so both
        # places have to be checked before the answer is allowed into a shared cache at all.
        carries_cookie = bool(response.cookies) or response.has_header("Set-Cookie")
        if request.path in _public_document_paths() and not carries_cookie:
            # Only a deploy changes these, and the response holds no data. A response carrying
            # a Set-Cookie is never shared: a cache that stored one would replay it - and the
            # session clearing it does - to another visitor.
            response["Cache-Control"] = "public, max-age=300"
        else:
            response["Cache-Control"] = "no-store"
        # Django varies a session-aware response on its cookie; a shared cache has to key on
        # that as well as on the token, or one visitor's answer is served to another.
        response["Vary"] = "Cookie, Authorization"
        return response
