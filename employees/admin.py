from django.contrib import admin, messages

from .models import Employee


@admin.register(Employee)
class EmployeeAdmin(admin.ModelAdmin):
    list_display = (
        "employee_code",
        "full_name",
        "department",
        "shift",
        "factory_site",
        "is_active",
        "must_change_pin",
        "employment_start_date",
    )
    search_fields = (
        "employee_code",
        "user__first_name",
        "user__last_name",
    )
    list_filter = (
        "is_active",
        "must_change_pin",
        "department",
        "shift",
        "factory_site",
    )
    list_select_related = (
        "user",
        "department",
        "shift",
        "factory_site",
    )
    exclude = ("pin_hash",)
    actions = ("activate_employees", "deactivate_employees")

    @admin.display(ordering="user__last_name", description="Full name")
    def full_name(self, obj):
        return obj.user.get_full_name()

    def has_add_permission(self, request):
        # Employee creation belongs to the supervisor form, which requires a PIN.
        return False

    @admin.action(description="Activate selected employees")
    def activate_employees(self, request, queryset):
        count = self._set_activity(queryset, True)
        self.message_user(request, f"Activated {count} employee(s).", messages.SUCCESS)

    @admin.action(description="Deactivate selected employees")
    def deactivate_employees(self, request, queryset):
        count = self._set_activity(queryset, False)
        self.message_user(
            request,
            f"Deactivated {count} employee(s).",
            messages.SUCCESS,
        )

    @staticmethod
    def _set_activity(queryset, is_active):
        count = 0
        for employee in queryset.select_related("user"):
            if employee.is_active != is_active:
                employee.is_active = is_active
                employee.save(update_fields=["is_active", "updated_at"])
                count += 1
        return count
