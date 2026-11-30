"""The admin is read-only, shows no health model and never renders a token digest."""

import pytest
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.test import Client
from django.urls import reverse

from records import models as M


@pytest.fixture
def staff(db):
    return get_user_model().objects.create_user("operator", password="operator-password-1")


@pytest.fixture
def staff_client(staff):
    staff.is_staff = True
    staff.save()
    client = Client()
    client.force_login(staff)
    return client


def token_url(name, token=None):
    args = [token.pk] if token is not None else []
    return reverse(f"admin:records_apitoken_{name}", args=args)


def test_the_token_admin_refuses_add(staff_client):
    assert staff_client.get(token_url("add")).status_code == 403


def test_the_token_admin_refuses_delete_and_keeps_the_row(staff_client):
    token, _ = M.ApiToken.issue(get_user_model().objects.get(username="operator"), "health-mcp")

    response = staff_client.post(token_url("delete", token), {"post": "yes"})

    assert response.status_code == 403
    assert M.ApiToken._default_manager.filter(pk=token.pk).exists()


def test_the_token_admin_renders_a_row_as_text_and_offers_no_save(staff_client, api_token):
    token, _ = api_token

    body = staff_client.get(token_url("change", token)).content.decode()

    assert 'name="name"' not in body
    assert 'name="_save"' not in body
    assert token_url("delete", token) not in body


def test_the_token_pages_never_show_the_digest_or_the_secret(staff_client, api_token):
    token, secret = api_token

    for url in (token_url("changelist"), token_url("change", token)):
        body = staff_client.get(url).content.decode()
        assert token.key_hash not in body, url
        assert secret not in body, url


def test_the_changelist_offers_no_bulk_action(staff_client, api_token):
    body = staff_client.get(token_url("changelist")).content.decode()

    assert 'name="action"' not in body


def test_no_axes_model_reaches_the_admin():
    """The plugin's attempt pages stay out: the admin holds accounts and token metadata."""
    assert [model for model in admin.site._registry if model._meta.app_label == "axes"] == []


def test_a_non_staff_account_is_sent_to_the_login_page(staff_client):
    staff_client.logout()
    staff_client.force_login(get_user_model().objects.create_user("bob", password="bob-password-1"))

    response = staff_client.get(token_url("changelist"))

    assert response.status_code == 302
    assert reverse("admin:login") in response["Location"]
