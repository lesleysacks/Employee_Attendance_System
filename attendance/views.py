from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views import View
from django.views.decorators.cache import never_cache
from django.views.generic import DetailView, ListView

from core.demo_urls import build_demo_absolute_url
from core.models import FactoryAccessToken
from employees.models import Employee

from .forms import EmployeeVerificationForm
from .models import AttendanceSession
from .services import (
    ACTION_HANDLERS,
    BREAK_END_ACTION,
    BREAK_START_ACTION,
    CLOCK_IN_ACTION,
    CLOCK_OUT_ACTION,
    AttendanceActionError,
    clear_failed_verifications,
    clear_verified_employee_session,
    consume_clock_out_summary,
    generate_qr_png,
    get_available_actions,
    get_clocking_panel_session,
    get_valid_access_token,
    perform_attendance_action,
    record_failed_verification,
    store_clock_out_summary,
    store_verified_employee_session,
    token_is_valid,
    validate_verified_employee_session,
    verification_is_locked,
    verify_employee_credentials,
)


ACCESS_ERROR_MESSAGE = "This factory access link is invalid or unavailable."
INVALID_CREDENTIALS_MESSAGE = "Employee code or PIN is incorrect."
LOCKOUT_MESSAGE = "Too many failed attempts. Please try again in 5 minutes."

ACTION_BUTTONS = {
    CLOCK_IN_ACTION: {
        "label": "Clock In",
        "button_class": "btn-primary",
    },
    BREAK_START_ACTION: {
        "label": "Start Break",
        "button_class": "btn-outline-primary",
    },
    BREAK_END_ACTION: {
        "label": "End Break",
        "button_class": "btn-primary",
    },
    CLOCK_OUT_ACTION: {
        "label": "Clock Out",
        "button_class": "btn-outline-danger",
    },
}

ACTION_SUCCESS_MESSAGES = {
    CLOCK_IN_ACTION: "Clocked in successfully.",
    BREAK_START_ACTION: "Break started successfully.",
    BREAK_END_ACTION: "Break ended successfully.",
    CLOCK_OUT_ACTION: "Clocked out successfully.",
}


def access_error_response(request):
    return render(
        request,
        "attendance/access_error.html",
        {"access_error_message": ACCESS_ERROR_MESSAGE},
        status=403,
    )


class StaffRequiredMixin(LoginRequiredMixin, UserPassesTestMixin):
    def test_func(self):
        return self.request.user.is_staff


@method_decorator(never_cache, name="dispatch")
class FactoryEntryView(View):
    def get(self, request, token):
        access_token = get_valid_access_token(token)
        if access_token is None:
            return access_error_response(request)
        return render(
            request,
            "attendance/scan_entry.html",
            {"access_token": access_token},
        )


@method_decorator(never_cache, name="dispatch")
class EmployeeVerifyView(View):
    template_name = "attendance/employee_verify.html"

    def get_access_token(self):
        return get_valid_access_token(self.kwargs["token"])

    def get(self, request, token):
        access_token = self.get_access_token()
        if access_token is None:
            return access_error_response(request)
        return render(
            request,
            self.template_name,
            {
                "access_token": access_token,
                "form": EmployeeVerificationForm(),
            },
        )

    def post(self, request, token):
        access_token = self.get_access_token()
        if access_token is None:
            return access_error_response(request)

        form = EmployeeVerificationForm(request.POST)
        if verification_is_locked(request.session, access_token.pk):
            form.add_error(None, LOCKOUT_MESSAGE)
            return render(
                request,
                self.template_name,
                {"access_token": access_token, "form": form},
            )

        if form.is_valid():
            employee = verify_employee_credentials(
                form.cleaned_data["employee_code"],
                form.cleaned_data["pin"],
                access_token,
            )
            if employee is not None:
                clear_failed_verifications(request.session, access_token.pk)
                request.session.cycle_key()
                store_verified_employee_session(
                    request.session,
                    employee,
                    access_token,
                )
                return redirect("attendance:clocking")

        is_locked = record_failed_verification(request.session, access_token.pk)
        form.add_error(
            None,
            LOCKOUT_MESSAGE if is_locked else INVALID_CREDENTIALS_MESSAGE,
        )
        return render(
            request,
            self.template_name,
            {"access_token": access_token, "form": form},
        )


@method_decorator(never_cache, name="dispatch")
class ClockingPanelView(View):
    def get(self, request):
        employee, access_token = validate_verified_employee_session(
            request.session
        )
        if employee is None:
            if access_token is not None:
                return redirect("attendance:entry", token=access_token.token)
            return access_error_response(request)

        attendance_session = get_clocking_panel_session(employee)
        available_actions = get_available_actions(attendance_session)
        action_buttons = [
            {"action": action, **ACTION_BUTTONS[action]}
            for action in available_actions
        ]
        active_break = None
        if attendance_session is not None:
            active_break = attendance_session.break_periods.filter(
                is_complete=False
            ).first()

        return render(
            request,
            "attendance/clocking_panel.html",
            {
                "employee": employee,
                "access_token": access_token,
                "current_time": timezone.now(),
                "attendance_session": attendance_session,
                "active_break": active_break,
                "action_buttons": action_buttons,
            },
        )


@method_decorator(never_cache, name="dispatch")
class AttendanceActionView(View):
    http_method_names = ["post", "options"]

    def post(self, request, action):
        employee, access_token = validate_verified_employee_session(
            request.session
        )
        if employee is None:
            if access_token is not None:
                return redirect("attendance:entry", token=access_token.token)
            return access_error_response(request)

        if action not in ACTION_HANDLERS:
            messages.error(request, "Unknown attendance action.")
            return redirect("attendance:clocking")

        try:
            attendance_session = perform_attendance_action(
                action,
                employee,
                access_token,
                ip_address=request.META.get("REMOTE_ADDR") or None,
                user_agent=request.META.get("HTTP_USER_AGENT", "")[:1000],
            )
        except AttendanceActionError as exc:
            messages.error(request, str(exc))
            return redirect("attendance:clocking")

        messages.success(request, ACTION_SUCCESS_MESSAGES[action])
        if action == CLOCK_OUT_ACTION:
            store_clock_out_summary(request.session, attendance_session)
            clear_verified_employee_session(request.session)
            return redirect("attendance:clock_out_confirmation")
        return redirect("attendance:clocking")


@method_decorator(never_cache, name="dispatch")
class ClockOutConfirmationView(View):
    def get(self, request):
        summary = consume_clock_out_summary(request.session)
        if summary is None:
            return access_error_response(request)
        return render(
            request,
            "attendance/clock_out_confirmation.html",
            {"summary": summary},
        )


class EmployeeAttendanceHistoryView(StaffRequiredMixin, ListView):
    model = AttendanceSession
    template_name = "attendance/employee_history.html"
    context_object_name = "attendance_sessions"
    paginate_by = 20

    def get_employee(self):
        if not hasattr(self, "employee"):
            self.employee = get_object_or_404(
                Employee.objects.select_related("user"),
                pk=self.kwargs["pk"],
            )
        return self.employee

    def get_queryset(self):
        return AttendanceSession.objects.filter(
            employee=self.get_employee()
        ).select_related("shift", "factory_site")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["employee"] = self.get_employee()
        return context


class TokenQRView(StaffRequiredMixin, DetailView):
    model = FactoryAccessToken
    template_name = "attendance/token_qr.html"
    context_object_name = "access_token"
    queryset = FactoryAccessToken.objects.select_related("factory_site")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        entry_url = build_demo_absolute_url(
            reverse("attendance:entry", kwargs={"token": self.object.token}),
            request=self.request,
        )
        context["entry_url"] = entry_url
        context["token_is_valid"] = token_is_valid(self.object)
        return context


class TokenQRImageView(StaffRequiredMixin, View):
    def get(self, request, pk):
        access_token = get_object_or_404(
            FactoryAccessToken.objects.select_related("factory_site"),
            pk=pk,
        )
        entry_url = build_demo_absolute_url(
            reverse("attendance:entry", kwargs={"token": access_token.token}),
            request=request,
        )
        response = HttpResponse(generate_qr_png(entry_url), content_type="image/png")
        response["Cache-Control"] = "no-store"
        response["Content-Disposition"] = 'inline; filename="factory-entry-qr.png"'
        response["X-QR-Target"] = entry_url
        return response
