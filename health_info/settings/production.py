"""Private HTTPS deployment; require explicit installation configuration."""

import os

from django.core.exceptions import ImproperlyConfigured

from .base import *  # noqa: F403
from .base import DATA_DIR, env_list, env_text, trusted_proxy

# The words tools/check_no_private_data.py treats as a synthetic value; a test keeps the two
# lists identical. A key that carries one of them is printed somewhere in this repository,
# so it protects nothing: an operator can only have copied it.
PLACEHOLDER_MARKERS = (
    "changeme",
    "development-only",
    "django-insecure",
    "example",
    "not-for-real",
    "placeholder",
    "synthetic",
)


def secret_problem(secret):
    """What is wrong with the configured key, or None when it can be shipped."""
    if len(secret) < 50 or secret.startswith("REPLACE"):
        return (
            "Set a random HEALTH_INFO_SECRET_KEY of at least 50 characters, or point "
            "HEALTH_INFO_SECRET_KEY_FILE at a Docker or Podman secret."
        )
    marker = next((marker for marker in PLACEHOLDER_MARKERS if marker in secret.lower()), None)
    if marker is None:
        return None
    # The key itself is never echoed: this message can land in a log.
    return (
        f"HEALTH_INFO_SECRET_KEY carries the placeholder marker {marker!r}, which appears "
        "in this repository's own documentation and tests, so anything shipped with it is "
        "signed with a public value. Generate one with `python -c 'import secrets; print("
        "secrets.token_urlsafe(64))'`, or point HEALTH_INFO_SECRET_KEY_FILE at a Docker or "
        "Podman secret."
    )


SECRET_KEY = env_text("HEALTH_INFO_SECRET_KEY")
ALLOWED_HOSTS = env_list("HEALTH_INFO_ALLOWED_HOSTS")
CSRF_TRUSTED_ORIGINS = env_list("HEALTH_INFO_CSRF_TRUSTED_ORIGINS")
if problem := secret_problem(SECRET_KEY):
    raise ImproperlyConfigured(problem)
if not ALLOWED_HOSTS or any("*" in host or "://" in host for host in ALLOWED_HOSTS):
    raise ImproperlyConfigured(
        "Set explicit HEALTH_INFO_ALLOWED_HOSTS without schemes or wildcards."
    )
if not os.environ.get("HEALTH_INFO_DATA_DIR") or not DATA_DIR.is_absolute():
    raise ImproperlyConfigured("Set HEALTH_INFO_DATA_DIR to absolute, private host-local storage.")
if any(not origin.startswith("https://") or "*" in origin for origin in CSRF_TRUSTED_ORIGINS):
    raise ImproperlyConfigured("HEALTH_INFO_CSRF_TRUSTED_ORIGINS must contain exact HTTPS origins.")
# The container healthcheck calls /healthz over loopback, so it cannot be a public host and
# must not be redirected to HTTPS. It watches the API's readiness probe, which reads the
# database, so that path needs the same exemption as the plain one.
ALLOWED_HOSTS = [*ALLOWED_HOSTS, "127.0.0.1", "localhost"]
SECURE_REDIRECT_EXEMPT = [r"^healthz$", r"^api/v1/healthz$"]
DEBUG = False
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
LANGUAGE_COOKIE_SECURE = True
SECURE_SSL_REDIRECT = True
SECURE_HSTS_SECONDS = 31536000
# The same named peer that waitress believes owns the protocol header: a client that can
# reach the port without going through the proxy cannot claim to have arrived over HTTPS.
TRUSTED_PROXY = trusted_proxy()
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https") if TRUSTED_PROXY else None
