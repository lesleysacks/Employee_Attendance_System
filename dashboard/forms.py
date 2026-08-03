from django import forms

from attendance.models import AttendanceSession
from core.models import Department, FactorySite, Shift


class DashboardFilterForm(forms.Form):
    LATE_STATUS_CHOICES = (
        ("", "All punctuality"),
        ("late", "Late"),
        ("on_time", "On time"),
    )

    date = forms.DateField(
        required=False,
        widget=forms.DateInput(attrs={"type": "date", "class": "form-control"}),
        error_messages={"invalid": "Enter a valid date."},
    )
    factory_site = forms.ModelChoiceField(
        queryset=FactorySite.objects.none(),
        required=False,
        empty_label="All factory sites",
    )
    department = forms.ModelChoiceField(
        queryset=Department.objects.none(),
        required=False,
        empty_label="All departments",
    )
    shift = forms.ModelChoiceField(
        queryset=Shift.objects.none(),
        required=False,
        empty_label="All shifts",
    )
    status = forms.ChoiceField(
        required=False,
        choices=(("", "All statuses"), *AttendanceSession.Status.choices),
    )
    late_status = forms.ChoiceField(
        required=False,
        choices=LATE_STATUS_CHOICES,
    )
    q = forms.CharField(
        required=False,
        max_length=100,
        widget=forms.TextInput(
            attrs={"placeholder": "Code or employee name", "class": "form-control"}
        ),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["factory_site"].queryset = FactorySite.objects.filter(
            is_active=True
        )
        self.fields["department"].queryset = Department.objects.filter(is_active=True)
        self.fields["shift"].queryset = Shift.objects.filter(is_active=True)
        for name in (
            "factory_site",
            "department",
            "shift",
            "status",
            "late_status",
        ):
            self.fields[name].widget.attrs["class"] = "form-select"
