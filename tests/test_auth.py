"""Session auth: the axes lockout, the lockout page, remember me, cookies, password change."""

import logging

from django.conf import settings
from django.test import Client
from django.urls import reverse

LOCKOUT_LIMIT = settings.AXES_FAILURE_LIMIT
WRONG = {"username": "alice", "password": "wrong"}
RIGHT = {"username": "alice", "password": "alice-password-1"}


def fail(client, path=None, **extra):
    return client.post(path or reverse("login"), WRONG, **extra)


def lock_out(client, path=None, **extra):
    """Fail until the limiter answers; the request that reaches the limit is the one told."""
    for _ in range(LOCKOUT_LIMIT - 1):
        assert fail(client, path, **extra).status_code == 200
    response = fail(client, path, **extra)
    assert response.status_code == 429
    return response


def test_five_wrong_passwords_answer_the_lockout_page(client, user):
    response = lock_out(client)

    assert response["Content-Type"].startswith("text/html")
    body = response.content.decode()
    assert "Too many sign-in attempts" in body
    # The limit the page quotes is the one this project configured.
    assert f"after {LOCKOUT_LIMIT} failed attempts" in body
    assert "site-header" in body
    # Not even the right password gets through while the pause runs.
    assert client.post(reverse("login"), RIGHT).status_code == 429


def test_another_client_address_is_unaffected(client, user):
    lock_out(client, REMOTE_ADDR="10.1.1.1")

    response = client.post(reverse("login"), RIGHT, REMOTE_ADDR="10.2.2.2")

    assert response.status_code == 302


def test_the_limiter_counts_the_forwarded_address_behind_the_proxy(client, user):
    """REMOTE_ADDR is the proxy for everybody; the address it forwards is the client."""
    proxy = {"REMOTE_ADDR": "172.18.0.5"}
    lock_out(client, HTTP_X_FORWARDED_FOR="203.0.113.9", **proxy)

    def sign_in(forwarded):
        """A fresh window, so a session from the previous attempt cannot answer for it."""
        return Client().post(reverse("login"), RIGHT, HTTP_X_FORWARDED_FOR=forwarded, **proxy)

    # The address that failed is the one that is paused, whatever the proxy's own address.
    assert sign_in("203.0.113.9").status_code == 429
    # Another client behind the same proxy is not locked out by a stranger's failures.
    assert sign_in("198.51.100.7").status_code == 302


def test_a_successful_sign_in_clears_earlier_failures(user):
    first = Client()
    for _ in range(LOCKOUT_LIMIT - 1):
        assert fail(first).status_code == 200
    assert first.post(reverse("login"), RIGHT).status_code == 302

    # A fresh window: if the count had survived, the fourth failure here would pause it.
    second = Client()
    for _ in range(LOCKOUT_LIMIT - 1):
        assert fail(second).status_code == 200

    assert second.post(reverse("login"), RIGHT).status_code == 302


def test_the_admin_login_is_on_the_same_counter(client, user):
    user.is_staff = True
    user.is_superuser = True
    user.save()
    admin_login = "/admin/login/"
    lock_out(client, admin_login, next="/admin/")

    response = client.post(admin_login, {**RIGHT, "next": "/admin/"})

    assert response.status_code == 429
    assert "Too many sign-in attempts" in response.content.decode()


def test_a_lockout_is_logged_on_the_axes_logger(client, user, caplog):
    # The axes logger does not propagate, so pytest's handler is attached to it here.
    axes_log = logging.getLogger("axes")
    axes_log.addHandler(caplog.handler)
    caplog.set_level(logging.WARNING, logger="axes")
    try:
        lock_out(client)
    finally:
        axes_log.removeHandler(caplog.handler)

    lines = [record.getMessage() for record in caplog.records if record.name.startswith("axes")]
    assert any(line.startswith("AXES: Locking out") for line in lines), lines


def test_login_sets_an_httponly_lax_session_cookie(client, user):
    response = client.post(reverse("login"), RIGHT)
    assert response.status_code == 302
    cookie = client.cookies[settings.SESSION_COOKIE_NAME]
    assert settings.SESSION_COOKIE_NAME == "__Host-health_info_session"
    assert cookie["httponly"]
    assert cookie["samesite"] == "Lax"


def test_an_unticked_remember_me_ends_the_session_with_the_browser(client, user):
    client.post(reverse("login"), RIGHT)
    remembered = Client()
    remembered.post(reverse("login"), {**RIGHT, "remember_me": "on"})

    assert client.session.get_expire_at_browser_close() is True
    assert remembered.session.get_expire_at_browser_close() is False


def test_the_form_offers_remember_me_and_is_checked_by_default(client):
    body = client.get(reverse("login")).content.decode()

    assert 'name="remember_me"' in body
    assert "checked" in body


def test_a_signed_in_visitor_is_sent_on_instead_of_shown_the_form(logged_in):
    response = logged_in.get(reverse("login"))

    assert response.status_code == 302
    assert response["Location"] == reverse("records:dashboard")


def test_a_signed_in_visitor_asking_for_a_page_gets_that_page(logged_in):
    response = logged_in.get(reverse("login"), {"next": reverse("records:tokens")})

    assert response.status_code == 302
    assert response["Location"] == reverse("records:tokens")


def test_password_change_ends_other_sessions(user, logged_in):
    other = Client()
    other.force_login(user)
    assert other.get(reverse("records:dashboard")).status_code == 200
    response = logged_in.post(
        reverse("password"),
        {
            "old_password": "alice-password-1",
            "new_password1": "alice-password-2",
            "new_password2": "alice-password-2",
        },
    )
    assert response.status_code == 302
    assert other.get(reverse("records:dashboard")).status_code == 302


def test_healthz_is_anonymous_and_carries_no_account_data(client, user):
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert "alice" not in response.content.decode()


def test_sign_out_requires_post(client, user):
    client.force_login(user)
    assert client.get(reverse("logout")).status_code == 405
    assert client.post(reverse("logout")).status_code == 302
