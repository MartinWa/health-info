"""One log line per request: method, path, status and duration - never the query string."""

import json
import logging
import re

import pytest
from django.contrib.sessions.backends.db import SessionStore
from django.db import DatabaseError
from django.urls import reverse

from health_info.settings.base import NeedsTraceback, NoQueryString
from records import views as V

SENTINEL = "SECRETSENTINEL"

LINE = re.compile(r"^(GET|POST) (\S+) (\d{3}) \d+\.\dms$")


@pytest.fixture
def capture_into(caplog):
    """Attach the capture handler to a logger that does not propagate, and detach it again."""
    attached = []

    def attach(*names):
        caplog.set_level(logging.INFO)
        for name in names:
            logger = logging.getLogger(name)
            logger.addHandler(caplog.handler)
            attached.append(logger)
        return caplog

    yield attach
    for logger in attached:
        logger.removeHandler(caplog.handler)


def request_lines(caplog):
    return [record.getMessage() for record in caplog.records if record.name == "records.request"]


def test_one_line_per_request_carries_method_path_status_and_duration(caplog, logged_in):
    caplog.set_level(logging.INFO, logger="records.request")

    logged_in.get(reverse("records:dashboard"))

    lines = request_lines(caplog)
    assert len(lines) == 1
    assert LINE.match(lines[0]), lines
    assert lines[0].split()[1] == reverse("records:dashboard")
    assert lines[0].split()[2] == "200"


def test_a_request_that_fails_is_logged_with_its_status(caplog, logged_in):
    caplog.set_level(logging.INFO, logger="records.request")

    response = logged_in.get("/nowhere")

    assert response.status_code == 404
    lines = request_lines(caplog)
    assert len(lines) == 1
    assert lines[0].startswith("GET /nowhere 404 ")


def test_a_list_page_is_one_line_too(caplog, logged_in):
    caplog.set_level(logging.INFO, logger="records.request")

    logged_in.get(reverse("records:measurements_list"))

    assert len(request_lines(caplog)) == 1


def test_the_query_string_never_reaches_a_log_record(caplog, logged_in):
    caplog.set_level(logging.INFO)
    caplog.set_level(logging.INFO, logger="records.request")

    response = logged_in.get(f"{reverse('records:search')}?q={SENTINEL}")

    assert response.status_code == 200
    logged = [record.getMessage() for record in caplog.records]
    assert any(line.startswith(f"GET {reverse('records:search')} 200 ") for line in logged), logged
    assert [line for line in logged if SENTINEL in line] == []
    assert all(SENTINEL not in str(record.args) for record in caplog.records)


def test_a_view_that_raises_is_logged_as_a_500(caplog, logged_in, monkeypatch):
    caplog.set_level(logging.INFO, logger="records.request")

    def explode(request, template, context=None, **kwargs):
        raise RuntimeError("sentinel-crash")

    monkeypatch.setattr(V, "render", explode)
    logged_in.raise_request_exception = False

    response = logged_in.get(reverse("records:dashboard"))

    assert response.status_code == 500
    lines = request_lines(caplog)
    assert len(lines) == 1
    assert lines[0].startswith(f"GET {reverse('records:dashboard')} 500 ")
    assert "sentinel-crash" not in response.content.decode()


def test_a_broken_session_load_still_gets_the_branded_500_page(logged_in, monkeypatch):
    """The handler answers without touching the session whose load just failed."""

    def broken_load(self):
        raise DatabaseError("sentinel-session-load")

    monkeypatch.setattr(SessionStore, "load", broken_load)
    logged_in.raise_request_exception = False

    response = logged_in.get(reverse("records:dashboard"))

    assert response.status_code == 500
    page = response.content.decode()
    assert "Something went wrong" in page
    assert "Server Error (500)" not in page


def test_the_log_filter_strips_a_query_string_from_a_record():
    record = logging.LogRecord(
        "django.request", logging.WARNING, __file__, 1, "Not Found: /search?q=%s", (SENTINEL,), None
    )

    assert NoQueryString().filter(record) is True

    assert "?" not in record.getMessage()
    assert SENTINEL not in record.getMessage()


def test_no_request_line_in_any_logger_carries_a_query_string(capture_into, caplog, logged_in):
    caplog.set_level(logging.INFO, logger="records.request")
    # Both of these refuse to propagate, so the capture handler is attached to each of them.
    capture_into("django.server", "django.request")

    logged_in.get(f"/nowhere?q={SENTINEL}")
    logged_in.get(f"{reverse('records:search')}?q={SENTINEL}")
    logged_in.get(f"{reverse('records:measurements_list')}?source=owner&q={SENTINEL}")

    messages = [record.getMessage() for record in caplog.records]
    assert any(message.startswith("GET /search ") for message in messages), messages
    assert [message for message in messages if SENTINEL in message] == []
    assert [message for message in messages if "?" in message] == []


def test_runserver_writes_no_access_line_of_its_own():
    # The middleware is the single access line; an INFO access record cannot be emitted here.
    assert logging.getLogger("django.server").getEffectiveLevel() >= logging.WARNING


def test_a_handled_500_is_one_access_line_and_no_status_only_record(
    capture_into, caplog, api, patch_render
):
    """The API layer answers 500 itself: django.request has no second line to add."""
    caplog.set_level(logging.INFO, logger="records.request")
    capture_into("django.request")
    api.post(
        "/api/v1/goals",
        data=json.dumps({"metric": "body_weight", "direction": "decrease", "target": 88}),
        content_type="application/json",
    )

    def explode(schema, obj, warnings=(), with_envelope=True):
        raise RuntimeError("sentinel-crash")

    patch_render(explode)
    response = api.get("/api/v1/goals")

    assert response.status_code == 500
    lines = [record.getMessage() for record in caplog.records if record.name == "records.request"]
    assert (
        len([line for line in lines if line.endswith(" 500" + " " + line.rsplit(" ", 1)[1])]) == 1
    )
    assert [line for line in lines if line.startswith("GET /api/v1/goals 500 ")], lines
    status_only = [
        record
        for record in caplog.records
        if record.name == "django.request" and record.exc_info is None
    ]
    assert status_only == []


def test_an_unhandled_500_keeps_one_traceback_record(capture_into, caplog, logged_in, monkeypatch):
    caplog.set_level(logging.INFO, logger="records.request")
    capture_into("django.request")

    def explode(request, template, context=None, **kwargs):
        raise RuntimeError("sentinel-crash")

    monkeypatch.setattr(V, "render", explode)
    logged_in.raise_request_exception = False

    response = logged_in.get(reverse("records:dashboard"))

    assert response.status_code == 500
    handler = [
        record
        for record in caplog.records
        if record.name == "django.request" and record.exc_info is not None
    ]
    assert len(handler) == 1, [record.getMessage() for record in caplog.records]
    assert NeedsTraceback().filter(handler[0]) is True


def test_the_traceback_filter_drops_a_status_only_record():
    status_only = logging.LogRecord(
        "django.request", logging.ERROR, __file__, 1, "Internal Server Error: /", None, None
    )
    raised = logging.LogRecord(
        "django.request",
        logging.ERROR,
        __file__,
        1,
        "Internal Server Error: /",
        None,
        (RuntimeError, RuntimeError("boom"), None),
    )

    assert NeedsTraceback().filter(status_only) is False
    assert NeedsTraceback().filter(raised) is True
