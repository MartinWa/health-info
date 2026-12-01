"""The response headers: a strict policy on every page, and nothing a browser may share."""

import re
from pathlib import Path

import pytest
from django.test import Client
from django.urls import reverse

TEMPLATES = Path(__file__).resolve().parent.parent / "records/templates"
DIRECTIVES = (
    "default-src 'self'",
    "script-src 'self'",
    "style-src 'self'",
    "img-src 'self' data:",
    "form-action 'self'",
    "frame-ancestors 'none'",
    "base-uri 'self'",
    "object-src 'none'",
)
INLINE = re.compile(r"<script(?![^>]*\ssrc\s*=)[^>]*>", re.I)
DATA_BLOCK = re.compile(r'type\s*=\s*"application/(?:ld\+)?json"', re.I)
NONCE = re.compile(r"\snonce\s*=", re.I)
NONCE_VALUE = re.compile(r"'nonce-([^']+)'")


def assert_strict_policy(response):
    policy = response["Content-Security-Policy"]
    for directive in DIRECTIVES:
        assert directive in policy, directive
    assert "unsafe-inline" not in policy
    assert "unsafe-eval" not in policy
    assert "*" not in policy


def inline_scripts(html):
    """Blocks a browser would run without a nonce: anything else has to be just data."""
    return [
        tag for tag in INLINE.findall(html) if not DATA_BLOCK.search(tag) and not NONCE.search(tag)
    ]


def test_a_page_carries_the_policy_and_it_allows_no_inline_code(logged_in):
    response = logged_in.get(reverse("records:dashboard"))
    assert response["Content-Type"].startswith("text/html")
    assert_strict_policy(response)


def test_a_page_nobody_is_signed_in_to_also_carries_it(client):
    response = client.get(reverse("login"))
    assert response.status_code == 200
    assert_strict_policy(response)


def test_the_docs_page_carries_the_policy_too_and_stays_anonymous(client):
    response = client.get("/api/v1/docs")

    assert response.status_code == 200
    assert response["Content-Type"].startswith("text/html")
    assert_strict_policy(response)
    # Its one inline block is JSON data, which the policy never runs.
    assert inline_scripts(response.content.decode()) == []
    assert 'type="application/json"' in response.content.decode()


def test_the_spec_is_json_and_carries_no_policy(client):
    response = client.get("/api/v1/openapi.json")

    assert response.status_code == 200
    assert response["Content-Type"].startswith("application/json")
    assert "Content-Security-Policy" not in response


@pytest.mark.parametrize("url", ["/", "/measurements/new", "/quick", "/tokens"])
def test_no_rendered_page_carries_an_inline_script_or_a_style_attribute(url, logged_in):
    body = logged_in.get(url).content.decode()
    assert inline_scripts(body) == [], url
    assert re.search(r"\sstyle\s*=", body) is None, url


def test_the_one_inline_script_is_the_theme_bootstrap_and_it_carries_the_nonce(logged_in):
    response = logged_in.get(reverse("records:dashboard"))
    body = response.content.decode()
    nonce = NONCE_VALUE.search(response["Content-Security-Policy"])
    assert nonce, response["Content-Security-Policy"]
    tags = [tag for tag in INLINE.findall(body) if not DATA_BLOCK.search(tag)]
    assert tags, "the theme has to be pinned before the first paint, so it is inline"
    assert all(f'nonce="{nonce.group(1)}"' in tag for tag in tags), tags


def test_no_template_holds_an_inline_script_a_style_attribute_or_a_handler():
    offenders = []
    for path in sorted(TEMPLATES.rglob("*")):
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8")
        offenders += [f"{path.name}: inline script {tag}" for tag in inline_scripts(text)]
        if re.search(r"\sstyle\s*=", text):
            offenders.append(f"{path.name}: style attribute")
        if re.search(r"\son(?:click|change|input|submit|load|focus|blur)\s*=", text, re.I):
            offenders.append(f"{path.name}: inline handler")
    assert offenders == []


@pytest.mark.parametrize(
    "url",
    [
        "/",
        "/healthz",
        "/api/v1/goals",
        "/api/v1/docs",
        "/api/v1/openapi.json",
        "/static/records/app.css",
        "/nowhere",
    ],
)
def test_no_route_answers_with_a_cors_header(url, logged_in, api):
    for client in (logged_in, api, Client()):
        response = client.get(url, HTTP_ORIGIN="https://elsewhere.example")
        assert response.status_code in (200, 302, 401, 404), url
        assert not [
            name for name in response.headers if name.lower().startswith("access-control-")
        ], (url, client)


def test_a_preflight_is_not_answered_with_cors_permission(logged_in):
    for url in (reverse("records:dashboard"), "/api/v1/notes"):
        response = logged_in.options(
            url,
            HTTP_ORIGIN="https://elsewhere.example",
            HTTP_ACCESS_CONTROL_REQUEST_METHOD="POST",
        )
        assert not [
            name for name in response.headers if name.lower().startswith("access-control-")
        ], url


def test_a_signed_in_page_is_never_left_in_a_cache(logged_in):
    response = logged_in.get(reverse("records:dashboard"))

    assert response["Cache-Control"] == "no-store"


def test_an_anonymous_page_is_not_marked_no_store(client):
    response = client.get("/healthz")

    assert response.status_code == 200
    assert "Cache-Control" not in response
