"""Site routing: session auth, admin, liveness probe, the JSON API, then the app."""

from django.contrib import admin
from django.contrib.auth.models import AnonymousUser
from django.contrib.auth.views import LogoutView, PasswordChangeView
from django.http import HttpResponse
from django.shortcuts import render
from django.template.loader import render_to_string
from django.templatetags.static import static
from django.urls import include, path
from django.views.generic import RedirectView
from django.views.i18n import set_language

from health_info.context_processors import app_info
from records.api import api
from records.views import LoginView, healthz, release_status


def not_found(request, exception):
    return render(request, "404.html", status=404)


def server_error(request):
    context = {**app_info(request), "user": AnonymousUser()}
    return HttpResponse(render_to_string("500.html", context), status=500)


handler404 = not_found
handler500 = server_error


urlpatterns = [
    path("api/v1/", api.urls),
    path("", include("records.urls")),
    path("login/", LoginView.as_view(template_name="records/login.html"), name="login"),
    path("logout/", LogoutView.as_view(), name="logout"),
    path(
        "password/",
        PasswordChangeView.as_view(template_name="records/password.html", success_url="/"),
        name="password",
    ),
    path("i18n/setlang/", set_language, name="set_language"),
    # Signed-in only: the answer says whether this build is behind, so it is not public.
    path("release-status/", release_status, name="release_status"),
    path("admin/", admin.site.urls),
    # Browsers and link unfurlers ask for this path even with a <link rel="icon">, and the ones
    # that cannot read an SVG need the raster icon the redirect points at.
    path("favicon.ico", RedirectView.as_view(url=static("records/favicon.ico"), permanent=True)),
    # Anonymous root probe: no health data, no account data.
    path("healthz", healthz, name="healthz"),
]
