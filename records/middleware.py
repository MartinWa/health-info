"""Timezone activation and the API-only body limit, cache headers and JSON errors."""

import json
import logging
import secrets
import time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.conf import settings
from django.core.exceptions import RequestDataTooBig
from django.middleware.locale import LocaleMiddleware
from django.utils import timezone
from django.utils.cache import patch_vary_headers
from django.utils.translation import activate

from records.models import Person

from .api import api
from .api.contract import API_PREFIX, STATUS_CODES, error_response, is_api_path

API_BODY_LIMIT = 64 * 1024
CONVERTED_STATUSES = (400, 403, 404, 405, 500)
CSP = (
    "default-src 'self'; script-src 'self' 'nonce-{nonce}'; style-src 'self'; "
    "img-src 'self' data:; form-action 'self'; frame-ancestors 'none'; base-uri 'self'; "
    "object-src 'none'"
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
    """The policy for every HTML answer, the two public documents included.

    The swagger page carries no executable inline script: its only inline block is a JSON data
    block, which no policy executes, and the bootstrap loads from static. The one inline script
    the app itself ships is the theme bootstrap in the page head, which has to run before the
    first paint, so it is allowed by a per-response nonce and nothing else is.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.csp_nonce = secrets.token_urlsafe(16)
        response = self.get_response(request)
        if response.get("Content-Type", "").startswith(("text/html", "application/xhtml+xml")):
            response["Content-Security-Policy"] = CSP.format(nonce=request.csp_nonce)
        return response


DEFAULT_LANGUAGE = "en"
ENGLISH_ONLY_PREFIXES = ("/admin/", API_PREFIX)


def is_english_only(path):
    return any(
        path == prefix.rstrip("/") or path.startswith(prefix) for prefix in ENGLISH_ONLY_PREFIXES
    )


def supported_language(code):
    offered = {language for language, _ in settings.LANGUAGES}
    return code if code in offered else DEFAULT_LANGUAGE


class UiLocaleMiddleware(LocaleMiddleware):
    """Serve the language the cookie names, and English for everything else.

    The browser's Accept-Language header is ignored on purpose: a first visit is English, and
    only the selector in the account menu changes the language. The admin and the JSON API stay
    English whatever the cookie says.
    """

    def process_request(self, request):
        if is_english_only(request.path):
            language = DEFAULT_LANGUAGE
        else:
            language = supported_language(request.COOKIES.get(settings.LANGUAGE_COOKIE_NAME))
        activate(language)
        request.LANGUAGE_CODE = language

    def process_response(self, request, response):
        language = getattr(request, "LANGUAGE_CODE", DEFAULT_LANGUAGE)
        response.headers.setdefault("Content-Language", language)
        if not is_english_only(request.path):
            patch_vary_headers(response, ("Cookie",))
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


def _too_large():
    return error_response(
        413,
        STATUS_CODES[413][0],
        f"Request body must be {API_BODY_LIMIT // 1024} KiB or less.",
    )


def _converted(response):
    """A page Django renders on its own must never answer under /api/v1."""
    if response.get("Content-Type", "").startswith("application/json"):
        return None
    if 300 <= response.status_code < 400:
        return error_response(404, *STATUS_CODES[404])
    if response.status_code not in CONVERTED_STATUSES:
        return None
    code, message = STATUS_CODES[response.status_code]
    converted = error_response(response.status_code, code, message)
    if allow := response.get("Allow"):
        converted["Allow"] = allow
    return converted


def _public_document_paths():
    """The docs and the spec are public documents: no auth, no data, no per-request change."""
    root = API_PREFIX.rstrip("/")
    return {f"{root}{api.openapi_url}", f"{root}{api.docs_url}"}


class ApiGuardMiddleware:
    """A 64 KiB body limit on /api/v1, no-store for a signed-in visitor, JSON for every failure.

    This sits above WhiteNoiseMiddleware and above authentication, so an answer WhiteNoise
    serves never carries a user: it is passed through unchanged, with the caching headers
    WhiteNoise set. Every response that needs the user is rendered below authentication,
    where the attribute exists.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if not is_api_path(request.path):
            response = self.get_response(request)
            user = getattr(request, "user", None)
            if user is not None and user.is_authenticated:
                response["Cache-Control"] = "no-store"
            return response
        response = self._api_response(request)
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

    def _api_response(self, request):
        length = request.META.get("CONTENT_LENGTH") or ""
        size = int(length) if length.isdigit() else 0
        if size > API_BODY_LIMIT:
            return _too_large()
        if (
            size
            and request.method not in ("GET", "HEAD", "OPTIONS")
            and not (request.content_type or "").startswith("application/json")
        ):
            return error_response(415, *STATUS_CODES[415])
        try:
            response = self.get_response(request)
        except RequestDataTooBig:
            return _too_large()
        return _converted(response) or response
