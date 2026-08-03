from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import F, Q

from core.models import FactoryAccessToken, FactorySite, Shift
from employees.models import Employee


class AttendanceSession(models.Model):
    class Status(models.TextChoices):
        NOT_STARTED = "NOT_STARTED", "Not started"
        WORKING = "WORKING", "Working"
        ON_BREAK = "ON_BREAK", "On break"
        COMPLETED = "COMPLETED", "Completed"
        INCOMPLETE = "INCOMPLETE", "Incomplete"

    employee = models.ForeignKey(Employee, on_delete=models.PROTECT)
    shift = models.ForeignKey(Shift, on_delete=models.PROTECT)
    factory_site = models.ForeignKey(FactorySite, on_delete=models.PROTECT)
    work_date = models.DateField()
    clock_in_time = models.DateTimeField(blank=True, null=True)
    clock_out_time = models.DateTimeField(blank=True, null=True)
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.NOT_STARTED,
    )
    is_late = models.BooleanField(default=False)
    late_minutes = models.PositiveIntegerField(default=0)
    total_break_minutes = models.PositiveIntegerField(default=0)
    total_work_minutes = models.PositiveIntegerField(default=0)
    is_complete = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-work_date", "-created_at"]
        indexes = [
            models.Index(
                fields=["employee", "work_date"],
                name="attend_emp_work_idx",
            ),
            models.Index(
                fields=["factory_site", "work_date"],
                name="attend_site_work_idx",
            ),
            models.Index(
                fields=["status", "work_date"],
                name="attend_status_work_idx",
            ),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["employee"],
                condition=Q(is_complete=False),
                name="one_unfinished_session_per_employee",
            )
        ]

    def __str__(self):
        return f"{self.employee} — {self.work_date} ({self.get_status_display()})"


class AttendanceEvent(models.Model):
    class Action(models.TextChoices):
        CLOCK_IN = "CLOCK_IN", "Clock in"
        BREAK_START = "BREAK_START", "Break start"
        BREAK_END = "BREAK_END", "Break end"
        CLOCK_OUT = "CLOCK_OUT", "Clock out"
        MANUAL_CORRECTION = "MANUAL_CORRECTION", "Manual correction"

    attendance_session = models.ForeignKey(
        AttendanceSession,
        on_delete=models.PROTECT,
        related_name="events",
    )
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT)
    action = models.CharField(max_length=20, choices=Action.choices)
    timestamp = models.DateTimeField()
    factory_site = models.ForeignKey(FactorySite, on_delete=models.PROTECT)
    access_token = models.ForeignKey(
        FactoryAccessToken,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
    )
    ip_address = models.GenericIPAddressField(blank=True, null=True)
    user_agent = models.TextField(blank=True)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["timestamp", "created_at"]
        indexes = [
            models.Index(
                fields=["employee", "timestamp"],
                name="event_emp_time_idx",
            ),
            models.Index(
                fields=["action", "timestamp"],
                name="event_action_time_idx",
            ),
        ]

    def save(self, *args, **kwargs):
        if self.pk and not self._state.adding:
            raise ValidationError("Attendance events are immutable.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Attendance events cannot be deleted.")

    def __str__(self):
        return f"{self.employee} — {self.get_action_display()} at {self.timestamp}"


class BreakPeriod(models.Model):
    attendance_session = models.ForeignKey(
        AttendanceSession,
        on_delete=models.CASCADE,
        related_name="break_periods",
    )
    start_time = models.DateTimeField()
    end_time = models.DateTimeField(blank=True, null=True)
    duration_minutes = models.PositiveIntegerField(default=0)
    is_complete = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["start_time", "created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["attendance_session"],
                condition=Q(is_complete=False),
                name="one_open_break_per_session",
            ),
            models.CheckConstraint(
                condition=(
                    Q(is_complete=False, end_time__isnull=True)
                    | Q(is_complete=True, end_time__gt=F("start_time"))
                ),
                name="valid_break_completion",
            ),
        ]

    def clean(self):
        super().clean()
        if self.end_time is not None and self.end_time <= self.start_time:
            raise ValidationError(
                {"end_time": "Break end time must be later than its start time."}
            )

    def __str__(self):
        return f"Break for {self.attendance_session} at {self.start_time}"
