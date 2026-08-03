from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views import View
from django.views.decorators.cache import never_cache
from django.views.generic import DetailView

from core.models import FactoryAccessToken

from .forms import EmployeeVerificationForm
from .services import (
    clear_failed_verifications,
    generate_qr_png,
    get_valid_access_token,
    record_failed_verification,
    store_verified_employee_session,
    token_is_valid,
    validate_verified_employee_session,
    verification_is_locked,
    verify_employee_credentials,
)


ACCESS_ERROR_MESSAGE = "This factory access link is invalid or unavailable."
INVALID_CREDENTIALS_MESSAGE = "Employee code or PIN is incorrect."
LOCKOUT_MESSAGE = "Too many failed attempts. Please try again in 5 minutes."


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

        return render(
            request,
            "attendance/clocking_panel.html",
            {
                "employee": employee,
                "access_token": access_token,
                "current_time": timezone.now(),
            },
        )


class TokenQRView(StaffRequiredMixin, DetailView):
    model = FactoryAccessToken
    template_name = "attendance/token_qr.html"
    context_object_name = "access_token"
    queryset = FactoryAccessToken.objects.select_related("factory_site")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        entry_url = self.request.build_absolute_uri(
            reverse("attendance:entry", kwargs={"token": self.object.token})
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
        entry_url = request.build_absolute_uri(
            reverse("attendance:entry", kwargs={"token": access_token.token})
        )
        response = HttpResponse(generate_qr_png(entry_url), content_type="image/png")
        response["Cache-Control"] = "no-store"
        response["Content-Disposition"] = 'inline; filename="factory-entry-qr.png"'
        response["X-QR-Target"] = entry_url
        return response
