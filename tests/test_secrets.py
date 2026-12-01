"""The production key the settings demand, and the vocabulary the hygiene guard shares."""

import importlib
import secrets

import pytest
from django.core.exceptions import ImproperlyConfigured

from tools import check_no_private_data as hygiene

PRODUCTION = "health_info.settings.production"
NEEDED = (
    "HEALTH_INFO_SECRET_KEY",
    "HEALTH_INFO_SECRET_KEY_FILE",
    "HEALTH_INFO_ALLOWED_HOSTS",
    "HEALTH_INFO_DATA_DIR",
    "HEALTH_INFO_CSRF_TRUSTED_ORIGINS",
)
HOST = "records.example.test"
# A sample value, written so that no line in this file looks like a real key to the
# guard that scans it.
PADDED_BASE64 = "YWJjZGVmZ2hpamtsbW5vcHFyc3R1dnd4eXo=="


def configured(monkeypatch, tmp_path, **env):
    """The production module, read again with exactly this environment."""
    for name in NEEDED:
        monkeypatch.delenv(name, raising=False)
    values = {
        "HEALTH_INFO_ALLOWED_HOSTS": HOST,
        "HEALTH_INFO_DATA_DIR": str(tmp_path / "data"),
        **env,
    }
    for name, value in values.items():
        monkeypatch.setenv(name, value)
    return importlib.reload(importlib.import_module(PRODUCTION))


def placeholder_key(marker):
    """A key long enough to pass the length rule that carries one marker."""
    return f"{marker}-{secrets.token_urlsafe(48)}"


def test_a_generated_key_is_accepted(monkeypatch, tmp_path):
    key = secrets.token_urlsafe(64)

    module = configured(monkeypatch, tmp_path, HEALTH_INFO_SECRET_KEY=key)

    assert module.secret_problem(key) is None
    assert module.SECRET_KEY == key


@pytest.mark.parametrize("marker", hygiene.PLACEHOLDER_MARKERS)
def test_every_marker_the_hygiene_guard_knows_is_refused(monkeypatch, tmp_path, marker):
    """Anything printed in this repository is a public value, whatever its length."""
    with pytest.raises(ImproperlyConfigured, match="placeholder marker"):
        configured(monkeypatch, tmp_path, HEALTH_INFO_SECRET_KEY=placeholder_key(marker))


def test_the_refusal_does_not_echo_the_key(monkeypatch, tmp_path):
    key = placeholder_key("synthetic")

    with pytest.raises(ImproperlyConfigured) as refusal:
        configured(monkeypatch, tmp_path, HEALTH_INFO_SECRET_KEY=key)

    assert key not in str(refusal.value)


def test_a_key_that_only_names_a_placeholder_in_another_case_is_refused(tmp_path, monkeypatch):
    with pytest.raises(ImproperlyConfigured, match="placeholder marker"):
        configured(monkeypatch, tmp_path, HEALTH_INFO_SECRET_KEY=placeholder_key("SYNTHETIC"))


def test_the_settings_and_the_guard_share_one_vocabulary(monkeypatch, tmp_path):
    """Two copies of the list, one test, so they cannot drift apart."""
    module = configured(monkeypatch, tmp_path, HEALTH_INFO_SECRET_KEY=secrets.token_urlsafe(64))

    assert module.PLACEHOLDER_MARKERS == hygiene.PLACEHOLDER_MARKERS


@pytest.mark.parametrize("marker", hygiene.PLACEHOLDER_MARKERS)
def test_the_guard_excuses_the_same_values(marker):
    assert hygiene.is_placeholder(placeholder_key(marker))


def test_the_guard_does_not_excuse_a_generated_value():
    assert not hygiene.is_placeholder(secrets.token_urlsafe(64))


def test_a_padded_base64_value_is_still_a_secret():
    """``=`` padding used to end the match before the value did."""
    assert hygiene.has_assigned_secret([f'SECRET_KEY = "{PADDED_BASE64}"'])


def test_an_unquoted_assignment_is_still_a_secret():
    assert hygiene.has_assigned_secret([f"HEALTH_INFO_SECRET_KEY={PADDED_BASE64}"])


def test_a_marker_in_the_name_does_not_excuse_the_value():
    """The exemption reads the matched value, not the line it sits on."""
    assert hygiene.has_assigned_secret(['EXAMPLE_TOKEN = "' + "z" * 40 + '"'])


def test_a_dotted_expression_is_not_a_secret():
    assert not hygiene.has_assigned_secret(['"tokens": M.ApiToken._default_manager.filter('])


@pytest.mark.parametrize("name", ["server.key", "bundle.pem", "cert.p12", "exports.rar"])
def test_the_key_and_archive_suffixes_are_flagged(name):
    assert hygiene.is_violation(name)
