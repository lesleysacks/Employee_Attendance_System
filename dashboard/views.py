import csv

from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin
from django.core.paginator import Paginator
from django.db.models import Prefetch
from django.http import HttpResponse
from django.utils import timezone
from django.views import View
from django.views.generic import DetailView, TemplateView

from attendance.models import AttendanceEvent, AttendanceSession, BreakPeriod

from .csv_utils import escape_csv_formula
from .forms import DashboardFilterForm
from .selectors import DashboardFilters, get_dashboard_data


class StaffRequiredMixin(LoginRequiredMixin, UserPassesTestMixin):
    def test_func(self):
        return self.request.user.is_staff


class DashboardFilterMixin:
    def get_filter_form(self):
        if not hasattr(self, "filter_form"):
            today = timezone.localdate()
            data = None
            if self.request.GET:
                data = self.request.GET.copy()
                if "date" not in data:
                    data["date"] = today.isoformat()
            self.filter_form = DashboardFilterForm(
                data,
                initial={"date": today},
            )
            if self.filter_form.is_bound:
                self.filter_form.is_valid()
        return self.filter_form

    def get_filters(self):
        form = self.get_filter_form()
        cleaned = form.cleaned_data if form.is_bound else {}
        site = cleaned.get("factory_site")
        department = cleaned.get("department")
        shift = cleaned.get("shift")
        return DashboardFilters(
            selected_date=cleaned.get("date") or timezone.localdate(),
            factory_site_id=site.pk if site else None,
            department_id=department.pk if department else None,
            shift_id=shift.pk if shift else None,
            status=cleaned.get("status", ""),
            late_status=cleaned.get("late_status", ""),
            search=cleaned.get("q", "").strip(),
        )

    def get_dashboard_data(self):
        if not hasattr(self, "dashboard_data"):
            self.dashboard_data = get_dashboard_data(self.get_filters())
        return self.dashboard_data

    def get_common_context(self):
        query_parameters = self.request.GET.copy()
        query_parameters.pop("page", None)
        return {
            "filter_form": self.get_filter_form(),
            "filters": self.get_filters(),
            "selected_date": self.get_filters().selected_date,
            "filter_query": query_parameters.urlencode(),
            "summary": self.get_dashboard_data().summary,
        }


class DashboardView(StaffRequiredMixin, DashboardFilterMixin, TemplateView):
    template_name = "dashboard/dashboard.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(self.get_common_context())
        rows = self.get_dashboard_data().rows
        context["register_rows"] = rows[:10]
        context["register_result_count"] = len(rows)
        return context


class DailyRegisterView(StaffRequiredMixin, DashboardFilterMixin, TemplateView):
    template_name = "dashboard/daily_register.html"
    paginate_by = 20

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(self.get_common_context())
        paginator = Paginator(self.get_dashboard_data().rows, self.paginate_by)
        page_obj = paginator.get_page(self.request.GET.get("page"))
        context.update(
            {
                "paginator": paginator,
                "page_obj": page_obj,
                "is_paginated": page_obj.has_other_pages(),
                "register_rows": page_obj.object_list,
            }
        )
        return context


class SessionDetailView(StaffRequiredMixin, DetailView):
    model = AttendanceSession
    template_name = "dashboard/session_detail.html"
    context_object_name = "attendance_session"
    queryset = AttendanceSession.objects.select_related(
        "employee__user",
        "employee__department",
        "employee__shift",
        "employee__factory_site",
        "shift",
        "factory_site",
    ).prefetch_related(
        Prefetch(
            "events",
            queryset=AttendanceEvent.objects.select_related("factory_site").order_by(
                "timestamp", "created_at"
            ),
        ),
        Prefetch(
            "break_periods",
            queryset=BreakPeriod.objects.order_by("start_time", "created_at"),
        ),
    )


class DailyRegisterCSVView(StaffRequiredMixin, DashboardFilterMixin, View):
    http_method_names = ["get", "head", "options"]

    @staticmethod
    def _local_time(value):
        return timezone.localtime(value).strftime("%H:%M") if value else ""

    def get(self, request, *args, **kwargs):
        filters = self.get_filters()
        response = HttpResponse(content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = (
            f'attachment; filename="attendance-register-{filters.selected_date:%Y-%m-%d}.csv"'
        )
        writer = csv.writer(response)
        writer.writerow(
            (
                "Work Date",
                "Employee Code",
                "Employee Name",
                "Department",
                "Shift",
                "Factory Site",
                "Status",
                "Clock In",
                "Clock Out",
                "Late",
                "Late Minutes",
                "Break Minutes",
                "Work Minutes",
                "Record Health",
            )
        )

        for row in self.get_dashboard_data().rows:
            session = row.session
            values = (
                filters.selected_date.isoformat(),
                row.employee.employee_code,
                row.employee.user.get_full_name().strip()
                or row.employee.user.get_username(),
                row.employee.department.name,
                row.employee.shift.name,
                row.employee.factory_site.name,
                session.get_status_display() if session else "Not clocked in",
                self._local_time(session.clock_in_time) if session else "",
                self._local_time(session.clock_out_time) if session else "",
                "Yes" if session and session.is_late else "No" if session else "",
                session.late_minutes if session else "",
                session.total_break_minutes if session else "",
                session.total_work_minutes if session else "",
                row.record_health,
            )
            writer.writerow(tuple(escape_csv_formula(value) for value in values))
        return response
