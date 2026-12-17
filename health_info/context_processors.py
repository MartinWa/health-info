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


def navigation(request):
    """The header's groups, less the domains this owner has turned off."""
    if not getattr(request.user, "is_authenticated", False):
        return {}
    from django.urls import reverse

    from records.models import disabled_domains
    from records.registries import NAV_GROUPS

    off = disabled_domains(request.user)
    groups = []
    for index, (label, rows) in enumerate(NAV_GROUPS, start=1):
        kept = [row for row in rows if row[2] is None or row[2] not in off]
        if not kept:
            continue
        groups.append(
            {
                "label": label,
                "id": f"nav-group-{index}",
                "current": False,
                "rows": [
                    {"title": title, "url": reverse(name), "current": False}
                    for title, name, _ in kept
                ],
            }
        )
    here = [
        row
        for group in groups
        for row in group["rows"]
        if request.path == row["url"] or request.path.startswith(row["url"].rstrip("/") + "/")
    ]
    if here:
        current = max(here, key=lambda row: len(row["url"]))
        current["current"] = True
        for group in groups:
            group["current"] = any(row is current for row in group["rows"])
    return {"nav_groups": groups, "domains_off": off}
