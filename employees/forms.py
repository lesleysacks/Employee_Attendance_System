import re

from django import forms
from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Q

from core.models import Department, FactorySite, Shift

from .models import Employee


PIN_ERROR = "Enter exactly 4 numeric digits."


def validate_pin(value):
    if not re.fullmatch(r"[0-9]{4}", value or ""):
        raise forms.ValidationError(PIN_ERROR)
    return value


def generate_unique_username(employee_code):
    user_model = get_user_model()
    normalized_code = re.sub(r"[^a-z0-9]+", "", employee_code.lower())
    base_username = f"employee_{normalized_code or 'account'}"
    username = base_username
    suffix = 2

    while user_model.objects.filter(username=username).exists():
        username = f"{base_username}_{suffix}"
        suffix += 1

    return username


class BootstrapFormMixin:
    def _apply_bootstrap_styles(self):
        for field in self.fields.values():
            if isinstance(field.widget, forms.CheckboxInput):
                css_class = "form-check-input"
            elif isinstance(field.widget, forms.Select):
                css_class = "form-select"
            else:
                css_class = "form-control"
            field.widget.attrs["class"] = css_class


class EmployeeCodeMixin:
    def clean_employee_code(self):
        employee_code = self.cleaned_data["employee_code"].strip().upper()
        if not employee_code:
            raise forms.ValidationError("Employee code cannot be empty.")
        return employee_code


class PinConfirmationMixin:
    pin_field_name = "temporary_pin"
    confirmation_field_name = "confirm_temporary_pin"

    def clean(self):
        cleaned_data = super().clean()
        pin = cleaned_data.get(self.pin_field_name)
        confirmation = cleaned_data.get(self.confirmation_field_name)
        if pin and confirmation and pin != confirmation:
            self.add_error(
                self.confirmation_field_name,
                "The PIN confirmation does not match.",
            )
        return cleaned_data


class EmployeeCreateForm(
    BootstrapFormMixin,
    EmployeeCodeMixin,
    PinConfirmationMixin,
    forms.ModelForm,
):
    first_name = forms.CharField(max_length=150)
    last_name = forms.CharField(max_length=150)
    temporary_pin = forms.CharField(
        label="Temporary PIN",
        max_length=4,
        strip=False,
        validators=[validate_pin],
        widget=forms.PasswordInput(attrs={"inputmode": "numeric", "autocomplete": "new-password"}),
    )
    confirm_temporary_pin = forms.CharField(
        label="Confirm temporary PIN",
        max_length=4,
        strip=False,
        validators=[validate_pin],
        widget=forms.PasswordInput(attrs={"inputmode": "numeric", "autocomplete": "new-password"}),
    )

    class Meta:
        model = Employee
        fields = (
            "first_name",
            "last_name",
            "employee_code",
            "department",
            "shift",
            "factory_site",
            "phone_number",
            "photo",
            "employment_start_date",
            "temporary_pin",
            "confirm_temporary_pin",
            "is_active",
        )
        widgets = {
            "employment_start_date": forms.DateInput(
                format="%Y-%m-%d",
                attrs={"type": "date"},
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["department"].queryset = Department.objects.filter(is_active=True)
        self.fields["shift"].queryset = Shift.objects.filter(is_active=True)
        self.fields["factory_site"].queryset = FactorySite.objects.filter(
            is_active=True
        )
        self._apply_bootstrap_styles()

    @transaction.atomic
    def save(self, commit=True):
        if not commit:
            raise ValueError("Employee creation must be committed atomically.")

        user_model = get_user_model()
        employee_code = self.cleaned_data["employee_code"]
        user = user_model(
            username=generate_unique_username(employee_code),
            first_name=self.cleaned_data["first_name"],
            last_name=self.cleaned_data["last_name"],
            is_active=self.cleaned_data["is_active"],
        )
        user.set_unusable_password()
        user.full_clean()
        user.save()

        employee = super().save(commit=False)
        employee.user = user
        employee.set_pin(self.cleaned_data["temporary_pin"])
        employee.must_change_pin = True
        employee.full_clean()
        employee.save()
        self.save_m2m()
        return employee


class EmployeeUpdateForm(
    BootstrapFormMixin,
    EmployeeCodeMixin,
    forms.ModelForm,
):
    first_name = forms.CharField(max_length=150)
    last_name = forms.CharField(max_length=150)

    class Meta:
        model = Employee
        fields = (
            "first_name",
            "last_name",
            "employee_code",
            "department",
            "shift",
            "factory_site",
            "phone_number",
            "photo",
            "employment_start_date",
            "is_active",
        )
        widgets = {
            "employment_start_date": forms.DateInput(
                format="%Y-%m-%d",
                attrs={"type": "date"},
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["first_name"].initial = self.instance.user.first_name
        self.fields["last_name"].initial = self.instance.user.last_name
        self.fields["department"].queryset = Department.objects.filter(
            Q(is_active=True) | Q(pk=self.instance.department_id)
        )
        self.fields["shift"].queryset = Shift.objects.filter(
            Q(is_active=True) | Q(pk=self.instance.shift_id)
        )
        self.fields["factory_site"].queryset = FactorySite.objects.filter(
            Q(is_active=True) | Q(pk=self.instance.factory_site_id)
        )
        self._apply_bootstrap_styles()

    @transaction.atomic
    def save(self, commit=True):
        if not commit:
            raise ValueError("Employee updates must be committed atomically.")

        employee = super().save(commit=False)
        user = employee.user
        user.first_name = self.cleaned_data["first_name"]
        user.last_name = self.cleaned_data["last_name"]
        user.full_clean()
        user.save(update_fields=["first_name", "last_name"])

        employee.full_clean()
        employee.save()
        self.save_m2m()
        return employee


class EmployeePinResetForm(
    BootstrapFormMixin,
    PinConfirmationMixin,
    forms.Form,
):
    pin_field_name = "new_pin"
    confirmation_field_name = "confirm_new_pin"

    new_pin = forms.CharField(
        label="New temporary PIN",
        max_length=4,
        strip=False,
        validators=[validate_pin],
        widget=forms.PasswordInput(attrs={"inputmode": "numeric", "autocomplete": "new-password"}),
    )
    confirm_new_pin = forms.CharField(
        label="Confirm new temporary PIN",
        max_length=4,
        strip=False,
        validators=[validate_pin],
        widget=forms.PasswordInput(attrs={"inputmode": "numeric", "autocomplete": "new-password"}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._apply_bootstrap_styles()

    def save(self, employee):
        employee.set_pin(self.cleaned_data["new_pin"])
        employee.must_change_pin = True
        employee.save(update_fields=["pin_hash", "must_change_pin", "updated_at"])
        return employee
