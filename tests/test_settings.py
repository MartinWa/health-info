"""The settings the security of a request depends on: cookies, HSTS and the axes position."""

import importlib
import secrets

import pytest
from axes.models import AccessAttempt
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.urls import reverse

PRODUCTION = "health_info.settings.production"
# Generated, never written down: a literal here would be a key the guard refuses.
REAL_KEY = secrets.token_urlsafe(64)
NEEDED = (
    "HEALTH_INFO_SECRET_KEY",
    "HEALTH_INFO_SECRET_KEY_FILE",
    "HEALTH_INFO_ALLOWED_HOSTS",
    "HEALTH_INFO_DATA_DIR",
    "HEALTH_INFO_CSRF_TRUSTED_ORIGINS",
)


def reload_production(monkeypatch, **env):
    """The production module, read again with exactly this environment."""
    for name in NEEDED:
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    return importlib.reload(importlib.import_module(PRODUCTION))


def configured(monkeypatch, tmp_path, **env):
    values = {
        "HEALTH_INFO_SECRET_KEY": REAL_KEY,
        "HEALTH_INFO_ALLOWED_HOSTS": "records.example.test",
        "HEALTH_INFO_DATA_DIR": str(tmp_path / "data"),
        **env,
    }
    return reload_production(monkeypatch, **values)


def test_the_host_cookie_name_is_kept():
    assert settings.SESSION_COOKIE_NAME == "__Host-health_info_session"


def test_the_production_cookies_are_secure(monkeypatch, tmp_path):
    module = configured(monkeypatch, tmp_path)

    assert module.SESSION_COOKIE_SECURE is True
    assert module.CSRF_COOKIE_SECURE is True
    assert module.SESSION_COOKIE_HTTPONLY is True
    assert module.SESSION_COOKIE_SAMESITE == "Lax"


def test_the_production_site_is_https_only_and_keeps_its_hsts(monkeypatch, tmp_path):
    module = configured(monkeypatch, tmp_path)

    assert module.SECURE_SSL_REDIRECT is True
    assert module.SECURE_HSTS_SECONDS == 31536000


def test_the_liveness_probe_is_exempt_from_the_https_redirect(monkeypatch, tmp_path):
    # Both probes: the plain one and the API's readiness probe the container now watches.
    assert configured(monkeypatch, tmp_path).SECURE_REDIRECT_EXEMPT == [
        r"^healthz$",
        r"^api/v1/healthz$",
    ]


def test_production_refuses_a_wildcard_host(monkeypatch, tmp_path):
    with pytest.raises(ImproperlyConfigured, match="without schemes or wildcards"):
        configured(monkeypatch, tmp_path, HEALTH_INFO_ALLOWED_HOSTS="*")


def test_production_refuses_a_short_secret(monkeypatch, tmp_path):
    with pytest.raises(ImproperlyConfigured, match="at least 50 characters"):
        configured(monkeypatch, tmp_path, HEALTH_INFO_SECRET_KEY="short")


def test_the_secret_can_come_from_a_file(monkeypatch, tmp_path):
    secret = tmp_path / "secret"
    secret.write_text(REAL_KEY, encoding="utf-8")

    module = reload_production(
        monkeypatch,
        HEALTH_INFO_SECRET_KEY_FILE=str(secret),
        HEALTH_INFO_ALLOWED_HOSTS="records.example.test",
        HEALTH_INFO_DATA_DIR=str(tmp_path / "data"),
    )

    assert module.SECRET_KEY == REAL_KEY
    assert module.DEBUG is False


def test_the_security_headers_are_installed():
    assert settings.MIDDLEWARE[0] == "records.middleware.RequestLogMiddleware"
    assert "django.middleware.security.SecurityMiddleware" in settings.MIDDLEWARE
    assert "django.middleware.csrf.CsrfViewMiddleware" in settings.MIDDLEWARE
    assert settings.X_FRAME_OPTIONS == "DENY"
    assert settings.SECURE_CONTENT_TYPE_NOSNIFF is True


def test_axes_runs_last_so_it_sees_a_finished_authentication():
    assert settings.MIDDLEWARE[-1] == "axes.middleware.AxesMiddleware"


def test_the_axes_backend_runs_before_the_model_backend():
    assert settings.AUTHENTICATION_BACKENDS == [
        "axes.backends.AxesStandaloneBackend",
        "django.contrib.auth.backends.ModelBackend",
    ]


def test_the_limiter_is_five_failures_per_username_and_address_for_an_hour():
    assert settings.AXES_ENABLED is True
    assert settings.AXES_FAILURE_LIMIT == 5
    assert settings.AXES_LOCKOUT_PARAMETERS == [["username", "ip_address"]]
    assert settings.AXES_COOLOFF_TIME == 1
    assert settings.AXES_RESET_ON_SUCCESS is True
    assert settings.AXES_HTTP_RESPONSE_CODE == 429
    assert settings.AXES_LOCKOUT_TEMPLATE == "records/lockout.html"


def test_case_variants_of_one_account_are_one_attempt_record(client, user):
    """Django matches a username case-insensitively, so the limiter has to as well."""
    variants = ["alice", "Alice", "aLiCe", "ALICE", "alice"]

    responses = [
        client.post(reverse("login"), {"username": variant, "password": "wrong-password"})
        for variant in variants
    ]

    # Five tries, not five per casing: the last one is already answered by the lockout.
    assert [response.status_code for response in responses] == [200, 200, 200, 200, 429]
    assert AccessAttempt.objects.count() == 1
    assert AccessAttempt.objects.get().username == "alice"
    # The pause holds whatever casing the right password arrives in.
    right = client.post(reverse("login"), {"username": "ALiCe", "password": "alice-password-1"})
    assert right.status_code == 429


def test_the_forwarded_address_is_what_the_limiter_counts():
    assert settings.AXES_IPWARE_META_PRECEDENCE_ORDER == (
        "HTTP_X_FORWARDED_FOR",
        "REMOTE_ADDR",
    )


def test_the_plugin_keeps_no_admin_page_of_its_own():
    assert settings.AXES_ENABLE_ADMIN is False


def test_the_axes_logger_writes_its_own_lines_to_the_console():
    logger = settings.LOGGING["loggers"]["axes"]

    assert logger["handlers"] == ["console"]
    assert logger["propagate"] is False
    assert settings.LOGGING["handlers"]["console"]["class"] == "logging.StreamHandler"


def test_a_failed_sign_in_keeps_no_password_in_its_attempt_record(user, client):
    """The row the limiter counts carries the failure, not what was typed into it."""
    client.post(reverse("login"), {"username": "alice", "password": "wrong-password-1"})

    attempt = AccessAttempt.objects.get()

    assert "wrong-password-1" not in attempt.post_data
    assert '"alice"' not in attempt.post_data


def test_a_failed_sign_in_keeps_no_return_url_in_its_attempt_record(user, client):
    """The masked row covers the return URL too, which can carry a search's query."""
    target = "/search?q=synthetic-search-term"

    client.post(
        f"{reverse('login')}?next={target}",
        {"username": "alice", "password": "wrong-password-1", "next": target},
    )

    attempt = AccessAttempt.objects.get()

    assert "synthetic-search-term" not in attempt.get_data
    assert "synthetic-search-term" not in attempt.post_data
    assert target not in attempt.get_data
    assert target not in attempt.post_data


def test_the_forwarded_protocol_is_believed_only_from_the_named_peer(monkeypatch, tmp_path):
    module = configured(
        monkeypatch,
        tmp_path,
        HEALTH_INFO_TRUST_PROXY="true",
        HEALTH_INFO_TRUSTED_PROXY="172.18.0.2",
    )

    assert module.TRUSTED_PROXY == "172.18.0.2"
    assert module.SECURE_PROXY_SSL_HEADER == ("HTTP_X_FORWARDED_PROTO", "https")


def test_without_a_named_peer_no_forwarded_protocol_is_believed(monkeypatch, tmp_path):
    module = configured(monkeypatch, tmp_path)

    assert module.TRUSTED_PROXY is None
    assert module.SECURE_PROXY_SSL_HEADER is None
