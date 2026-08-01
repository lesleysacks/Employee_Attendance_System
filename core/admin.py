from django.contrib import admin

from .models import Department, FactoryAccessToken, FactorySite, Shift


@admin.register(Department)
class DepartmentAdmin(admin.ModelAdmin):
    list_display = ("name", "code", "is_active", "created_at")
    search_fields = ("name", "code")
    list_filter = ("is_active",)
    ordering = ("name",)


@admin.register(FactorySite)
class FactorySiteAdmin(admin.ModelAdmin):
    list_display = ("name", "code", "is_active", "created_at")
    search_fields = ("name", "code")
    list_filter = ("is_active",)
    ordering = ("name",)


@admin.register(Shift)
class ShiftAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "start_time",
        "end_time",
        "crosses_midnight",
        "grace_period_minutes",
        "is_active",
    )
    search_fields = ("name",)
    list_filter = ("crosses_midnight", "is_active")
    readonly_fields = ("crosses_midnight",)
    ordering = ("start_time", "name")


@admin.register(FactoryAccessToken)
class FactoryAccessTokenAdmin(admin.ModelAdmin):
    list_display = (
        "shortened_token",
        "factory_site",
        "valid_from",
        "expires_at",
        "is_active",
        "validity_status",
    )
    search_fields = ("factory_site__name", "factory_site__code")
    list_filter = ("is_active", "factory_site")
    ordering = ("-created_at",)

    def get_readonly_fields(self, request, obj=None):
        if obj:
            return ("token", "created_at")
        return ()

    @admin.display(description="Token")
    def shortened_token(self, obj):
        return f"{str(obj.token)[:8]}…"

    @admin.display(boolean=True, description="Valid now")
    def validity_status(self, obj):
        return obj.is_valid
