"""The values every page's chrome needs: version, releases, repository and API reference."""

from django.conf import settings

from .releases import RELEASES_URL, REPOSITORY_URL, version_number


def app_info(request):
    # Imported here, not at module level: this module is pulled in by the URLconf while the
    # API package is itself still importing, and a second import edge at that moment deadlocks
    # the reloader.
    from records.api.contract import API_PREFIX

    return {
        "app_version": settings.APP_VERSION,
        "app_repository_url": REPOSITORY_URL,
        "app_releases_url": RELEASES_URL,
        "app_check_updates": settings.UPDATE_CHECK_ENABLED,
        "app_is_release": version_number(settings.APP_VERSION) is not None,
        "api_docs_url": f"{API_PREFIX.rstrip('/')}/docs",
    }
