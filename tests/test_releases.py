"""The version a build reports, and the check for a newer release in the footer."""

import json
from io import BytesIO

import pytest
from django.core.cache import cache
from django.urls import reverse

from health_info import releases


@pytest.fixture(autouse=True)
def clear_release_cache():
    cache.clear()
    yield
    cache.clear()


class FakeResponse(BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        self.close()
        return False


class FakeCache:
    """Keeps what it is given and remembers the timeout each write asked for."""

    def __init__(self):
        self.stored = {}
        self.timeouts = {}

    def get(self, key, default=None):
        return self.stored.get(key, default)

    def set(self, key, value, timeout=None):
        self.stored[key] = value
        self.timeouts[key] = timeout


def release_payload(tag, *, draft=False, prerelease=False):
    return json.dumps({"tag_name": tag, "draft": draft, "prerelease": prerelease}).encode()


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("1.2.3", (1, 2, 3)),
        ("v1.2.3", (1, 2, 3)),
        ("0.1.0", (0, 1, 0)),
        ("1.2", None),
        ("1.2.3-rc1", None),
        ("0.4.4-1-geae1bac-dirty", None),
        ("dev-eae1bac", None),
        ("development", None),
        ("01.2.3", None),
        ("", None),
        (None, None),
        (123, None),
        ("1.2.3" + "0" * 40, None),
    ],
)
def test_version_number_accepts_only_stable_tags(value, expected):
    assert releases.version_number(value) == expected


def test_latest_version_reads_and_caches_the_github_release(monkeypatch):
    calls = []

    def fake_urlopen(request, timeout):
        calls.append(request.full_url)
        return FakeResponse(release_payload("0.2.0"))

    monkeypatch.setattr(releases, "urlopen", fake_urlopen)

    assert releases.latest_version() == (0, 2, 0)
    assert releases.latest_version() == (0, 2, 0)
    assert calls == [releases.LATEST_RELEASE_API]


def test_a_page_load_that_finds_the_check_running_answers_without_asking_github(monkeypatch):
    """A burst of page loads must cost one GitHub call, not one per request."""
    calls = []

    def fake_urlopen(request, timeout):
        calls.append(request.full_url)
        return FakeResponse(release_payload("0.2.0"))

    monkeypatch.setattr(releases, "urlopen", fake_urlopen)
    releases._check_lock.acquire()
    try:
        assert releases.latest_version() is None
    finally:
        releases._check_lock.release()

    assert calls == []


def test_the_request_names_this_app_and_asks_within_a_short_timeout(monkeypatch):
    seen = {}

    def fake_urlopen(request, timeout):
        seen["user_agent"] = request.get_header("User-agent")
        seen["accept"] = request.get_header("Accept")
        seen["timeout"] = timeout
        return FakeResponse(release_payload("0.2.0"))

    monkeypatch.setattr(releases, "urlopen", fake_urlopen)
    releases.latest_version()

    assert seen == {
        "user_agent": "health-info-update-check",
        "accept": "application/vnd.github+json",
        "timeout": 3,
    }


@pytest.mark.parametrize(
    "payload",
    [
        release_payload("0.2.0", draft=True),
        release_payload("0.2.0", prerelease=True),
        release_payload("not-a-version"),
        b"not json",
        json.dumps(["0.2.0"]).encode(),
        b"x" * (releases.MAX_RESPONSE_BYTES + 1),
    ],
)
def test_latest_version_ignores_unusable_releases(monkeypatch, payload):
    monkeypatch.setattr(releases, "urlopen", lambda request, timeout: FakeResponse(payload))

    assert releases.latest_version() is None


def test_latest_version_survives_an_offline_installation(monkeypatch):
    def offline(request, timeout):
        raise OSError("network unreachable")

    monkeypatch.setattr(releases, "urlopen", offline)

    assert releases.latest_version() is None


def test_a_success_is_kept_for_six_hours_and_a_failure_for_one(monkeypatch):
    fake = FakeCache()
    monkeypatch.setattr(releases, "cache", fake)
    monkeypatch.setattr(
        releases, "urlopen", lambda request, timeout: FakeResponse(release_payload("0.2.0"))
    )
    releases.latest_version()

    assert fake.timeouts[releases.CACHE_KEY] == releases.CHECK_INTERVAL

    fake.stored.clear()
    monkeypatch.setattr(releases, "urlopen", lambda request, timeout: FakeResponse(b"not json"))
    releases.latest_version()

    assert fake.timeouts[releases.CACHE_KEY] == releases.FAILURE_INTERVAL


def test_update_available_is_none_when_the_check_is_disabled(settings, monkeypatch):
    settings.UPDATE_CHECK_ENABLED = False
    settings.APP_VERSION = "0.1.0"
    monkeypatch.setattr(releases, "latest_version", lambda: (9, 9, 9))

    assert releases.update_available() is None


def test_update_available_is_none_for_a_non_release_version(settings, monkeypatch):
    settings.UPDATE_CHECK_ENABLED = True
    settings.APP_VERSION = "0.4.4-1-geae1bac-dirty"
    monkeypatch.setattr(releases, "latest_version", lambda: (9, 9, 9))

    assert releases.update_available() is None


@pytest.mark.parametrize(
    ("current", "latest", "expected"),
    [
        ("0.1.0", (0, 1, 1), True),
        ("0.1.0", (0, 2, 0), True),
        ("0.1.0", (0, 1, 0), False),
        ("0.2.0", (0, 1, 9), False),
        ("0.1.0", None, None),
    ],
)
def test_update_available_compares_against_the_latest_release(
    settings, monkeypatch, current, latest, expected
):
    settings.UPDATE_CHECK_ENABLED = True
    settings.APP_VERSION = current
    monkeypatch.setattr(releases, "latest_version", lambda: latest)

    assert releases.update_available() is expected


@pytest.mark.django_db
def test_release_status_answers_the_signed_in_caller(logged_in, monkeypatch):
    monkeypatch.setattr("records.views.update_available", lambda: True)

    response = logged_in.get(reverse("release_status"))

    assert response.status_code == 200
    assert response.json() == {"update_available": True}
    assert "no-store" in response.headers["Cache-Control"]


@pytest.mark.django_db
def test_release_status_sends_an_anonymous_visitor_to_the_login_form(client):
    response = client.get(reverse("release_status"))

    assert response.status_code == 302
    assert response.headers["Location"].startswith("/login/")


@pytest.mark.django_db
def test_release_status_answers_no_other_method(logged_in):
    assert logged_in.post(reverse("release_status")).status_code == 405


def test_the_footer_links_the_releases_and_the_repository(client):
    body = client.get(reverse("login")).content.decode()

    assert releases.RELEASES_URL in body
    assert f'href="{releases.REPOSITORY_URL}"' in body
    assert "GitHub" in body
    assert "Update available" in body


def test_a_release_build_marks_the_footer_version_as_asking_for_the_status(logged_in, settings):
    settings.APP_VERSION = "0.4.4"
    settings.UPDATE_CHECK_ENABLED = True

    body = logged_in.get(reverse("records:dashboard")).content.decode()

    assert 'data-release-status-url="/release-status/"' in body
    assert "0.4.4" in body


def test_an_anonymous_visitor_is_never_asked_for_the_status(client, settings):
    """The route needs a session, so a page without one must not ask it and be redirected."""
    settings.APP_VERSION = "0.4.4"

    body = client.get(reverse("login")).content.decode()

    assert "data-release-status-url" not in body
    assert "0.4.4" in body


def test_a_working_copy_version_never_asks_for_the_status(logged_in, settings):
    settings.APP_VERSION = "0.4.4-1-geae1bac-dirty"

    body = logged_in.get(reverse("records:dashboard")).content.decode()

    assert "data-release-status-url" not in body
    assert "0.4.4-1-geae1bac-dirty" in body


def test_a_switched_off_check_keeps_the_version_and_drops_the_question(logged_in, settings):
    settings.APP_VERSION = "0.4.4"
    settings.UPDATE_CHECK_ENABLED = False

    body = logged_in.get(reverse("records:dashboard")).content.decode()

    assert "data-release-status-url" not in body
    assert releases.RELEASES_URL in body
