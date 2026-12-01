"""Admin sign-in is limited by axes, like every other sign-in, so the stock site is enough."""

from django.contrib.admin.apps import AdminConfig


class HealthInfoAdminConfig(AdminConfig):
    """Branding and the read-only token page live in records/admin.py."""
