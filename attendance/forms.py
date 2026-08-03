from django import forms


class EmployeeVerificationForm(forms.Form):
    employee_code = forms.CharField(
        label="Employee code",
        max_length=20,
        widget=forms.TextInput(
            attrs={
                "class": "form-control form-control-lg text-uppercase",
                "autocomplete": "username",
                "autocapitalize": "characters",
            }
        ),
    )
    pin = forms.RegexField(
        label="PIN",
        regex=r"^[0-9]{4}$",
        max_length=4,
        strip=False,
        error_messages={"invalid": "Enter exactly 4 numeric digits."},
        widget=forms.PasswordInput(
            attrs={
                "class": "form-control form-control-lg",
                "inputmode": "numeric",
                "autocomplete": "current-password",
            }
        ),
    )

    def clean_employee_code(self):
        return self.cleaned_data["employee_code"].strip().upper()
