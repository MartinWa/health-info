"""API tokens: the expiry the form accepts, the delete a dead token gets, and no race to 500."""

from datetime import timedelta

import pytest
from django.db import IntegrityError
from django.urls import reverse
from django.utils import timezone

from records import forms as F
from records import models as M
from records import views as V


def local(moment):
    return timezone.localtime(moment).strftime("%Y-%m-%dT%H:%M")


def test_active_means_neither_revoked_nor_expired(user):
    live, _ = M.ApiToken.issue(user, "live")
    revoked, _ = M.ApiToken.issue(user, "revoked")
    revoked.revoke()
    expired, _ = M.ApiToken.issue(user, "expired", expires_at=timezone.now() - timedelta(seconds=1))

    assert live.is_active is True
    assert revoked.is_active is False
    assert expired.is_active is False


def test_a_past_expiry_is_refused(user, logged_in):
    response = logged_in.post(
        reverse("records:tokens"),
        {"name": "already-over", "expires_at": local(timezone.now() - timedelta(minutes=1))},
    )

    assert response.status_code == 200
    assert response.context["form"].errors["expires_at"]
    assert not M.ApiToken._default_manager.filter(user=user).exists()


def test_an_expiry_beyond_the_horizon_is_refused(user, logged_in):
    response = logged_in.post(
        reverse("records:tokens"),
        {
            "name": "outlives-the-app",
            "expires_at": local(timezone.now() + timedelta(days=F.TOKEN_MAX_DAYS + 1)),
        },
    )

    assert response.status_code == 200
    assert response.context["form"].errors["expires_at"]
    assert not M.ApiToken._default_manager.filter(user=user).exists()


def test_an_expiry_inside_the_horizon_is_issued(user, logged_in):
    response = logged_in.post(
        reverse("records:tokens"),
        {"name": "health-mcp", "expires_at": local(timezone.now() + timedelta(days=30))},
    )

    assert response.context["new_token"]
    token = M.ApiToken._default_manager.get(user=user)
    assert timedelta(days=29) < token.expires_at - timezone.now() < timedelta(days=31)


def test_no_expiry_stays_allowed(user, logged_in):
    response = logged_in.post(reverse("records:tokens"), {"name": "health-mcp"})

    assert response.context["new_token"]
    assert M.ApiToken._default_manager.get(user=user).expires_at is None


def test_a_double_submit_is_a_field_error_and_never_a_500(user, logged_in, monkeypatch):
    """Both requests pass clean_name before either row exists; the constraint decides."""
    monkeypatch.setattr(F.TokenForm, "clean_name", lambda form: form.cleaned_data["name"])

    first = logged_in.post(reverse("records:tokens"), {"name": "health-mcp"})
    second = logged_in.post(reverse("records:tokens"), {"name": "health-mcp"})

    assert first.context["new_token"]
    assert second.status_code == 200
    assert second.context["form"].errors["name"] == [F.TOKEN_NAME_TAKEN]
    assert M.ApiToken._default_manager.filter(user=user, name="health-mcp").count() == 1


def test_an_audit_that_fails_takes_the_token_down_rather_than_the_name(
    user, logged_in, monkeypatch
):
    def explode(*args, **kwargs):
        raise IntegrityError("audit unavailable")

    monkeypatch.setattr(V, "audit", explode)

    with pytest.raises(IntegrityError):
        logged_in.post(reverse("records:tokens"), {"name": "health-mcp"})

    assert not M.ApiToken._default_manager.filter(user=user).exists()


def test_delete_requires_post(user, logged_in):
    token, _ = M.ApiToken.issue(user, "health-mcp")
    token.revoke()

    response = logged_in.get(reverse("records:token_delete", args=[token.pk]))

    assert response.status_code == 405
    assert M.ApiToken._default_manager.filter(pk=token.pk).exists()


def test_a_working_token_cannot_be_deleted(user, logged_in):
    token, _ = M.ApiToken.issue(user, "health-mcp")

    response = logged_in.post(reverse("records:token_delete", args=[token.pk]))

    assert response.status_code == 303
    assert response["Location"] == reverse("records:tokens")
    assert M.ApiToken._default_manager.filter(pk=token.pk).exists()


@pytest.mark.parametrize("dead", ["revoked", "expired"])
def test_a_dead_token_is_deleted_and_its_name_is_free_again(user, logged_in, dead):
    expires_at = timezone.now() - timedelta(minutes=1) if dead == "expired" else None
    token, _ = M.ApiToken.issue(user, "health-mcp", expires_at=expires_at)
    if dead == "revoked":
        token.revoke()

    response = logged_in.post(reverse("records:token_delete", args=[token.pk]))

    assert response.status_code == 303
    assert not M.ApiToken._default_manager.filter(pk=token.pk).exists()
    again = logged_in.post(reverse("records:tokens"), {"name": "health-mcp"})
    assert again.context["new_token"]


def test_another_accounts_token_cannot_be_deleted(user, other_client):
    token, _ = M.ApiToken.issue(user, "health-mcp")
    token.revoke()

    response = other_client.post(reverse("records:token_delete", args=[token.pk]))

    assert response.status_code == 404
    assert M.ApiToken._default_manager.filter(pk=token.pk).exists()


def test_the_delete_waits_for_the_row_to_be_confirmed(user, logged_in):
    token, _ = M.ApiToken.issue(user, "health-mcp")
    token.revoke()
    delete_url = reverse("records:token_delete", args=[token.pk])

    page = logged_in.get(reverse("records:tokens")).content.decode()
    confirmed = logged_in.get(reverse("records:tokens"), {"confirm": token.pk}).content.decode()

    assert f'?confirm={token.pk}"' in page
    assert delete_url not in page
    assert f'action="{delete_url}"' in confirmed


def test_an_expired_token_is_not_counted_on_the_settings_page(user, logged_in):
    M.ApiToken.issue(user, "expired", expires_at=timezone.now() - timedelta(seconds=1))
    M.ApiToken.issue(user, "live")

    response = logged_in.get(reverse("records:settings"))

    assert response.context["tokens"] == 1
