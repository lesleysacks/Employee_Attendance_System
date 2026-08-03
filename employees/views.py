from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect
from django.views import View
from django.views.generic import CreateView, DetailView, FormView, ListView, UpdateView

from core.models import Department, FactorySite, Shift

from .forms import EmployeeCreateForm, EmployeePinResetForm, EmployeeUpdateForm
from .models import Employee


class StaffRequiredMixin(LoginRequiredMixin, UserPassesTestMixin):
    def test_func(self):
        return self.request.user.is_staff


class EmployeeListView(StaffRequiredMixin, ListView):
    model = Employee
    template_name = "employees/employee_list.html"
    context_object_name = "employees"
    paginate_by = 20

    def get_queryset(self):
        queryset = Employee.objects.select_related(
            "user",
            "department",
            "shift",
            "factory_site",
        )
        search_query = self.request.GET.get("q", "").strip()
        if search_query:
            queryset = queryset.filter(
                Q(employee_code__icontains=search_query)
                | Q(user__first_name__icontains=search_query)
                | Q(user__last_name__icontains=search_query)
            )

        for field in ("department", "shift", "factory_site"):
            value = self.request.GET.get(field, "")
            if value.isdigit():
                queryset = queryset.filter(**{f"{field}_id": value})

        active_filter = self.request.GET.get("is_active", "")
        if active_filter.lower() in {"1", "true", "active"}:
            queryset = queryset.filter(is_active=True)
        elif active_filter.lower() in {"0", "false", "inactive"}:
            queryset = queryset.filter(is_active=False)
        return queryset

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(
            {
                "departments": Department.objects.all(),
                "shifts": Shift.objects.all(),
                "factory_sites": FactorySite.objects.all(),
                "filters": {
                    "q": self.request.GET.get("q", ""),
                    "department": self.request.GET.get("department", ""),
                    "shift": self.request.GET.get("shift", ""),
                    "factory_site": self.request.GET.get("factory_site", ""),
                    "is_active": self.request.GET.get("is_active", ""),
                },
            }
        )
        query_parameters = self.request.GET.copy()
        query_parameters.pop("page", None)
        context["pagination_query"] = query_parameters.urlencode()
        return context


class EmployeeCreateView(StaffRequiredMixin, CreateView):
    model = Employee
    form_class = EmployeeCreateForm
    template_name = "employees/employee_form.html"

    def form_valid(self, form):
        self.object = form.save()
        messages.success(self.request, "Employee created successfully.")
        return redirect("employees:detail", pk=self.object.pk)


class EmployeeDetailView(StaffRequiredMixin, DetailView):
    model = Employee
    template_name = "employees/employee_detail.html"
    context_object_name = "employee"
    queryset = Employee.objects.select_related(
        "user",
        "department",
        "shift",
        "factory_site",
    )


class EmployeeUpdateView(StaffRequiredMixin, UpdateView):
    model = Employee
    form_class = EmployeeUpdateForm
    template_name = "employees/employee_form.html"
    context_object_name = "employee"
    queryset = Employee.objects.select_related("user")

    def form_valid(self, form):
        self.object = form.save()
        messages.success(self.request, "Employee updated successfully.")
        return redirect("employees:detail", pk=self.object.pk)


class EmployeeStatusView(StaffRequiredMixin, View):
    target_is_active = None
    http_method_names = ["post", "options"]

    def post(self, request, pk):
        employee = get_object_or_404(
            Employee.objects.select_related("user"),
            pk=pk,
        )
        if employee.is_active != self.target_is_active:
            employee.is_active = self.target_is_active
            employee.save(update_fields=["is_active", "updated_at"])

        status = "activated" if self.target_is_active else "deactivated"
        messages.success(request, f"Employee {status} successfully.")
        return redirect("employees:detail", pk=employee.pk)

class EmployeePinResetView(StaffRequiredMixin, FormView):
    form_class = EmployeePinResetForm
    template_name = "employees/employee_reset_pin.html"

    def get_employee(self):
        if not hasattr(self, "employee"):
            self.employee = get_object_or_404(
                Employee.objects.select_related("user"),
                pk=self.kwargs["pk"],
            )
        return self.employee

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["employee"] = self.get_employee()
        return context

    def form_valid(self, form):
        employee = form.save(self.get_employee())
        messages.success(self.request, "Employee PIN reset successfully.")
        return redirect("employees:detail", pk=employee.pk)
