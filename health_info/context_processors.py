"""The three values every page's chrome needs: version, repository and API reference."""

from django.conf import settings

REPOSITORY_URL = "https://github.com/MartinWa/health-info"


def app_info(request):
    # Imported here, not at module level: this module is pulled in by the URLconf while the
    # API package is itself still importing, and a second import edge at that moment deadlocks
    # the reloader.
    from records.api.contract import API_PREFIX

    return {
        "app_version": settings.APP_VERSION,
        "app_repository_url": REPOSITORY_URL,
        "api_docs_url": f"{API_PREFIX.rstrip('/')}/docs",
    }
