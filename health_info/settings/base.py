"""Shared configuration; installation values belong in the private environment."""

import ipaddress
import logging
import os
import re
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent.parent
DATA_DIR = Path(os.environ.get("HEALTH_INFO_DATA_DIR", BASE_DIR / ".data"))


def env_bool(name, default=False):
    value = os.environ.get(name, str(default)).lower()
    if value not in {"true", "false", "1", "0"}:
        raise ImproperlyConfigured(f"{name} must be true or false.")
    return value in {"true", "1"}


def env_list(name):
    return [value.strip() for value in os.environ.get(name, "").split(",") if value.strip()]


def env_text(name, default=""):
    """Read a value from the environment, or from a file named by its NAME_FILE companion."""
    value = os.environ.get(name, "").strip()
    if value:
        return value
    path = os.environ.get(f"{name}_FILE", "").strip()
    if not path:
        return default
    try:
        return Path(path).read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise ImproperlyConfigured(f"Read {name}_FILE {path}: {exc}") from exc


def trusted_proxy():
    """The one peer whose forwarding headers are believed, or None when none are.

    Waitress compares the peer with this value literally, so it names a single address: a
    range would match nobody and every header would be cleared instead. Without it the
    server believes no peer, which is the safe default for a port that is not published.
    """
    address = os.environ.get("HEALTH_INFO_TRUSTED_PROXY", "").strip()
    if not env_bool("HEALTH_INFO_TRUST_PROXY"):
        return None
    if not address:
        raise ImproperlyConfigured(
            "Set HEALTH_INFO_TRUSTED_PROXY to the reverse proxy's address: the app reads "
            "X-Forwarded-For from that peer only, so the flag on its own would let any "
            "client that reaches the port choose the address it is counted against."
        )
    try:
        ipaddress.ip_address(address)
    except ValueError as error:
        raise ImproperlyConfigured(
            f"HEALTH_INFO_TRUSTED_PROXY must be one IP address, not {address!r}: waitress "
            "compares the peer with it literally, so a range or a host name matches nobody."
        ) from error
    return address


INSTALLED_APPS = [
    "health_info.admin_site.HealthInfoAdminConfig",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    # django-ninja renders its swagger UI from local static files when it is installed.
    "ninja",
    "records.apps.RecordsConfig",
    "axes",
]
MIDDLEWARE = [
    "records.middleware.RequestLogMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "records.middleware.ApiGuardMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    # Cookie only, and after the session: the language it activates is the one the visitor
    # chose, never the browser's Accept-Language.
    "records.middleware.UiLocaleMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "records.middleware.AccountTimezoneMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "records.middleware.ContentSecurityPolicyMiddleware",
    # Last, so it sees the request only after authentication has run and can turn a lockout
    # into the 429 page.
    "axes.middleware.AxesMiddleware",
]
ROOT_URLCONF = "health_info.urls"
WSGI_APPLICATION = "health_info.wsgi.application"
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "health_info.context_processors.app_info",
                "health_info.context_processors.navigation",
                "django.template.context_processors.request",
                "django.template.context_processors.i18n",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    }
]
DATABASES = {
    "default": {
        "ENGINE": "records.db.backends.sqlite3",
        "NAME": DATA_DIR / "db.sqlite3",
        "OPTIONS": {"timeout": 10, "transaction_mode": "IMMEDIATE"},
        "ATOMIC_REQUESTS": False,
        "CONN_MAX_AGE": 0,
    }
}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]
AUTHENTICATION_BACKENDS = [
    # Axes has to see the credentials before the model backend accepts them, so a locked-out
    # sign-in is refused rather than checked.
    "axes.backends.AxesStandaloneBackend",
    "django.contrib.auth.backends.ModelBackend",
]
# Five wrong passwords for one username from one client address pause that pair for an hour.
# The record lives in the database, so it is shared by every worker and survives a restart;
# a successful sign-in clears it early.
AXES_ENABLED = True
AXES_FAILURE_LIMIT = 5
AXES_LOCKOUT_PARAMETERS = [["username", "ip_address"]]
AXES_SENSITIVE_PARAMETERS = ["username", "ip_address", "next"]


def lockout_username(request, credentials=None):
    """The name the limiter counts, in the form the account is matched in.

    ``axes`` buckets the string exactly as submitted, while Django's ``ModelBackend``
    matches ``username__iexact``: without this, one account gets five tries per casing.
    """
    data = credentials if credentials is not None else getattr(request, "POST", {})
    name = data.get("username", "") if hasattr(data, "get") else ""
    return str(name or "").strip().lower()


AXES_USERNAME_CALLABLE = f"{__name__}.lockout_username"
AXES_COOLOFF_TIME = 1
AXES_RESET_ON_SUCCESS = True
AXES_RESET_COOL_OFF_ON_FAILURE_DURING_LOCKOUT = False
AXES_LOCKOUT_TEMPLATE = "records/lockout.html"
# The attempt row itself is what the limiter counts, so the extra access-line copy that
# axes can keep would only repeat the request log's own line with a username in it.
AXES_DISABLE_ACCESS_LOG = True
AXES_ENABLE_ACCESS_FAILURE_LOG = False
# The admin holds accounts and token metadata; attempts are the operator's logs and
# `manage.py axes_reset_username`, not a fourth page.
AXES_ENABLE_ADMIN = False
# Waitress replaces REMOTE_ADDR with the hop the trusted proxy appended and deletes the
# header from every other peer, so this order only has to prefer the value it already
# rewrote. Naming the proxy again in AXES_IPWARE_PROXY_TRUSTED_IPS does not work: ipware
# validates the whole chain it is handed, and by the time axes sees the request the chain
# is the one hop waitress left, so every address would resolve to nothing.
AXES_IPWARE_META_PRECEDENCE_ORDER = ("HTTP_X_FORWARDED_FOR", "REMOTE_ADDR")
LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "records:dashboard"
LOGOUT_REDIRECT_URL = "login"
LANGUAGE_CODE = "en"
LANGUAGES = [("en", "English"), ("sv", "Svenska")]
LOCALE_PATHS = [BASE_DIR / "locale"]
# The development container compiles the catalogue into its writable state volume, because the
# bind-mounted working copy belongs to the host user. Nothing sets this in a released image.
_extra_locale_dir = os.environ.get("HEALTH_INFO_LOCALE_DIR", "").strip()
if _extra_locale_dir:
    LOCALE_PATHS.insert(0, Path(_extra_locale_dir))
LANGUAGE_COOKIE_HTTPONLY = True
LANGUAGE_COOKIE_SAMESITE = "Lax"
TIME_ZONE = os.environ.get("HEALTH_INFO_TIME_ZONE", "Europe/Stockholm")
USE_I18N = True
USE_TZ = True
STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
WHITENOISE_ALLOW_ALL_ORIGINS = False
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
}
# Nothing uploads a file; every request body is a form or JSON, and /api/ has its own limit.
DATA_UPLOAD_MAX_MEMORY_SIZE = 1024 * 1024
SESSION_COOKIE_NAME = "__Host-health_info_session"
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"
X_FRAME_OPTIONS = "DENY"
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
MIGRATE_ON_START = env_bool("HEALTH_INFO_MIGRATE_ON_START", True)
MIGRATION_LOCK_TIMEOUT = 300
APP_VERSION = os.environ.get("HEALTH_INFO_VERSION", "development").strip() or "development"
UPDATE_CHECK_ENABLED = env_bool("HEALTH_INFO_UPDATE_CHECK", True)


class NeedsTraceback(logging.Filter):
    """A handled 500 is a status line only: the middleware already logged it, once."""

    def filter(self, record):
        return record.exc_info is not None


class NoQueryString(logging.Filter):
    """A query string never reaches a log line: filters and searches carry health terms."""

    def filter(self, record):
        message = record.getMessage()
        if "?" in message:
            record.msg = re.sub(r"\?\S*", "", message)
            record.args = ()
        return True


LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"concise": {"format": "%(asctime)s %(levelname)s %(name)s %(message)s"}},
    "filters": {
        "needs_traceback": {"()": f"{__name__}.NeedsTraceback"},
        "no_query_string": {"()": f"{__name__}.NoQueryString"},
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "concise",
            "filters": ["no_query_string"],
        }
    },
    "root": {"handlers": ["console"], "level": "INFO"},
    "loggers": {
        # The middleware is the single access line.
        "records.request": {"handlers": ["console"], "level": "INFO", "propagate": False},
        # runserver writes the whole request line, query string included. Silenced.
        "django.server": {"handlers": [], "level": "CRITICAL", "propagate": False},
        # Every refused sign-in and every lockout, so a guessing run is visible in the
        # container log and not only as a status code.
        "axes": {"handlers": ["console"], "level": "INFO", "propagate": False},
        # A 4xx already has its access line; a 5xx keeps its traceback.
        "django.request": {
            "handlers": ["console"],
            "level": "ERROR",
            "filters": ["needs_traceback"],
            "propagate": False,
        },
    },
}
