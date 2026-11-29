"""One log line per request: method, path, status and duration - never the query string."""

import logging
import re

from django.urls import reverse

from records import views as V

SENTINEL = "SECRETSENTINEL"

LINE = re.compile(r"^(GET|POST) (\S+) (\d{3}) \d+\.\dms$")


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
