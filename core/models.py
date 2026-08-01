import uuid

from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils import timezone


class TimestampedModel(models.Model):
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class Department(TimestampedModel):
    name = models.CharField(max_length=100, unique=True)
    code = models.CharField(max_length=20, unique=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]

    def _normalize(self):
        self.name = self.name.strip() if self.name is not None else self.name
        self.code = self.code.strip().upper() if self.code is not None else self.code

    def clean(self):
        super().clean()
        self._normalize()
        errors = {}
        if not self.name:
            errors["name"] = "Department name cannot be empty."
        if not self.code:
            errors["code"] = "Department code cannot be empty."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self._normalize()
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.name} ({self.code})"


class FactorySite(TimestampedModel):
    name = models.CharField(max_length=150)
    code = models.CharField(max_length=20, unique=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]

    def _normalize(self):
        self.name = self.name.strip() if self.name is not None else self.name
        self.code = self.code.strip().upper() if self.code is not None else self.code

    def clean(self):
        super().clean()
        self._normalize()
        errors = {}
        if not self.name:
            errors["name"] = "Factory site name cannot be empty."
        if not self.code:
            errors["code"] = "Factory site code cannot be empty."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self._normalize()
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.name} ({self.code})"


class Shift(TimestampedModel):
    name = models.CharField(max_length=100, unique=True)
    start_time = models.TimeField()
    end_time = models.TimeField()
    grace_period_minutes = models.PositiveSmallIntegerField(
        default=0,
        validators=[MinValueValidator(0), MaxValueValidator(120)],
    )
    crosses_midnight = models.BooleanField(default=False, editable=False)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["start_time", "name"]

    def _normalize(self):
        self.name = self.name.strip() if self.name is not None else self.name
        if self.start_time is not None and self.end_time is not None:
            self.crosses_midnight = self.end_time <= self.start_time

    def clean(self):
        super().clean()
        self._normalize()
        if not self.name:
            raise ValidationError({"name": "Shift name cannot be empty."})

    def save(self, *args, **kwargs):
        self._normalize()
        return super().save(*args, **kwargs)

    def __str__(self):
        return (
            f"{self.name} "
            f"({self.start_time.strftime('%H:%M')}–{self.end_time.strftime('%H:%M')})"
        )


class FactoryAccessToken(models.Model):
    factory_site = models.ForeignKey(FactorySite, on_delete=models.PROTECT)
    token = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    valid_from = models.DateTimeField()
    expires_at = models.DateTimeField()
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def clean(self):
        super().clean()
        if (
            self.valid_from is not None
            and self.expires_at is not None
            and self.expires_at <= self.valid_from
        ):
            raise ValidationError(
                {"expires_at": "Expiry time must be later than the valid-from time."}
            )

    @property
    def is_valid(self):
        now = timezone.now()
        return (
            self.is_active
            and self.factory_site.is_active
            and now >= self.valid_from
            and now < self.expires_at
        )

    def __str__(self):
        return f"{self.factory_site} token (expires {self.expires_at:%Y-%m-%d %H:%M})"
