"""Every UI route refuses a POST that carries no CSRF token, so none of them is exempt."""

import pytest
from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import Client
from django.urls import URLPattern, get_resolver, reverse
from django.views.generic import RedirectView

# The admin has its own forms and its own tests; the API takes a bearer token, not a session.
SKIPPED_NAMESPACES = ("admin:", "api:")


def parameters(pattern):
    """One reverse() argument per converter in the route, in the order it appears."""
    return [1 for _ in pattern.pattern.converters]


def routes():
    """(name, args) for every named Django route in the app, redirects apart."""
    found = {}

    def walk(patterns, namespace=""):
        for pattern in patterns:
            if hasattr(pattern, "url_patterns"):
                walk(pattern.url_patterns, f"{namespace}{pattern.namespace}:")
            elif isinstance(pattern, URLPattern) and pattern.name:
                if any(skip in namespace for skip in SKIPPED_NAMESPACES):
                    continue
                view_class = getattr(pattern.callback, "view_class", None)
                if view_class is RedirectView:
                    continue
                found[f"{namespace}{pattern.name}"] = parameters(pattern)

    walk(get_resolver().url_patterns)
    return sorted(found.items())


POST_ROUTES = routes()


def test_the_route_list_covers_the_state_changing_views():
    names = {name for name, _ in POST_ROUTES}

    assert {
        "login",
        "logout",
        "password",
        "records:tokens",
        "records:token_revoke",
        "records:token_delete",
        "records:quick",
        "records:quick_note",
        "records:purge",
        "records:export",
        "records:domain_setting",
        "records:measurements_delete",
    } <= names


def test_the_list_is_not_silently_empty():
    assert len(POST_ROUTES) > 50


@pytest.fixture
def signed_in(db):
    client = Client(enforce_csrf_checks=True)
    client.force_login(get_user_model().objects.create_user("csrf-user", password="x"))
    return client


@pytest.mark.parametrize(("route", "args"), POST_ROUTES)
def test_a_post_without_a_csrf_token_is_forbidden(signed_in, route, args):
    response = signed_in.post(reverse(route, args=args), {})

    assert response.status_code == 403


def test_the_csrf_middleware_is_installed():
    assert "django.middleware.csrf.CsrfViewMiddleware" in settings.MIDDLEWARE


def test_a_post_with_the_cookie_and_header_is_not_refused_for_csrf(signed_in):
    """The 403 above is the missing token, not the route: the same POST gets through with one."""
    signed_in.get(reverse("records:tokens"))
    token = signed_in.cookies["csrftoken"].value

    response = signed_in.post(
        reverse("records:tokens"), {"name": "health-mcp"}, HTTP_X_CSRFTOKEN=token
    )

    assert response.status_code == 200
