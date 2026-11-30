"""Django admin holds the operator's accounts and token metadata, never health records."""

from django.contrib import admin

from records.models import ApiToken

admin.site.site_header = "healthinfo"
admin.site.site_title = "healthinfo"
admin.site.index_title = "Accounts"


class ReadOnlyAdmin(admin.ModelAdmin):
    """A row here is read, never written: adding, changing and deleting are all refused."""

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def has_view_permission(self, request, obj=None):
        return request.user.is_staff


@admin.register(ApiToken)
class ApiTokenAdmin(ReadOnlyAdmin):
    list_display = ("name", "user", "prefix", "created_at", "last_used_at", "revoked_at")
    list_filter = ("revoked_at",)
    search_fields = ("name", "user__username")
    # The digest is what a bearer token is checked against, so it is neither rendered as a
    # value nor listed as a field. The one-time secret is not stored at all.
    exclude = ("key_hash",)
    readonly_fields = tuple(
        field.name for field in ApiToken._meta.fields if field.name != "key_hash"
    )
