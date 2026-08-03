from django.conf import settings
from django.contrib.auth.hashers import check_password, make_password
from django.core.exceptions import ValidationError
from django.db import models, transaction

from core.models import Department, FactorySite, Shift


class Employee(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    employee_code = models.CharField(max_length=20, unique=True)
    department = models.ForeignKey(Department, on_delete=models.PROTECT)
    shift = models.ForeignKey(Shift, on_delete=models.PROTECT)
    factory_site = models.ForeignKey(FactorySite, on_delete=models.PROTECT)
    phone_number = models.CharField(max_length=30, blank=True)
    photo = models.ImageField(
        upload_to="employee_photos/",
        blank=True,
        null=True,
    )
    pin_hash = models.CharField(max_length=128)
    must_change_pin = models.BooleanField(default=True)
    is_active = models.BooleanField(default=True)
    employment_start_date = models.DateField()
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["user__last_name", "user__first_name", "employee_code"]

    def _normalize_employee_code(self):
        if self.employee_code is not None:
            self.employee_code = self.employee_code.strip().upper()

    def clean(self):
        super().clean()
        self._normalize_employee_code()
        if not self.employee_code:
            raise ValidationError(
                {"employee_code": "Employee code cannot be empty."}
            )

    def save(self, *args, **kwargs):
        self._normalize_employee_code()
        update_fields = kwargs.get("update_fields")
        should_sync_activity = update_fields is None or "is_active" in update_fields

        with transaction.atomic():
            result = super().save(*args, **kwargs)
            if should_sync_activity and self.user_id:
                user = self.user
                if user.is_active != self.is_active:
                    user.is_active = self.is_active
                    user.save(update_fields=["is_active"])
        return result

    def set_pin(self, raw_pin):
        self.pin_hash = make_password(raw_pin)

    def check_pin(self, raw_pin):
        return check_password(raw_pin, self.pin_hash)

    def __str__(self):
        full_name = self.user.get_full_name().strip() or self.user.get_username()
        return f"{self.employee_code} — {full_name}"
