from django.contrib import admin

from .models import AttendanceEvent, AttendanceSession, BreakPeriod


@admin.register(AttendanceSession)
class AttendanceSessionAdmin(admin.ModelAdmin):
    list_display = (
        "employee",
        "work_date",
        "shift",
        "factory_site",
        "status",
        "clock_in_time",
        "clock_out_time",
        "is_late",
        "late_minutes",
        "total_break_minutes",
        "total_work_minutes",
        "is_complete",
    )
    search_fields = (
        "employee__employee_code",
        "employee__user__first_name",
        "employee__user__last_name",
    )
    list_filter = ("status", "is_late", "is_complete", "factory_site", "shift")
    list_select_related = ("employee", "employee__user", "shift", "factory_site")
    date_hierarchy = "work_date"

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(AttendanceEvent)
class AttendanceEventAdmin(admin.ModelAdmin):
    list_display = (
        "employee",
        "action",
        "timestamp",
        "factory_site",
        "attendance_session",
    )
    search_fields = (
        "employee__employee_code",
        "employee__user__first_name",
        "employee__user__last_name",
    )
    list_filter = ("action", "factory_site")
    list_select_related = (
        "employee",
        "employee__user",
        "factory_site",
        "attendance_session",
    )
    date_hierarchy = "timestamp"

    def get_readonly_fields(self, request, obj=None):
        if obj:
            return tuple(field.name for field in obj._meta.fields)
        return ("created_at",)

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(BreakPeriod)
class BreakPeriodAdmin(admin.ModelAdmin):
    list_display = (
        "attendance_session",
        "start_time",
        "end_time",
        "duration_minutes",
        "is_complete",
    )
    list_filter = ("is_complete",)
    list_select_related = (
        "attendance_session",
        "attendance_session__employee",
        "attendance_session__employee__user",
    )
