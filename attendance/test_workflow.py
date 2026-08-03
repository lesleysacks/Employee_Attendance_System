from datetime import date, datetime, time, timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core.models import Department, FactoryAccessToken, FactorySite, Shift
from employees.models import Employee

from .models import AttendanceEvent, AttendanceSession, BreakPeriod
from .services import (
    VERIFIED_SESSION_KEY,
    AttendanceActionError,
    clock_in,
    clock_out,
    end_break,
    start_break,
    store_verified_employee_session,
)


FAST_TEST_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]


class WorkflowFixtureMixin:
    def setUp(self):
        super().setUp()
        self.department = Department.objects.create(name="Production", code="PROD")
        self.shift = Shift.objects.create(
            name="Day Shift",
            start_time=time(6),
            end_time=time(18),
            grace_period_minutes=5,
        )
        self.site = FactorySite.objects.create(name="Main Factory", code="MAIN")
        self.token = FactoryAccessToken.objects.create(
            factory_site=self.site,
            valid_from=self.at(1, 0),
            expires_at=self.at(6, 0),
        )
        self.employee = self.create_employee()

    def at(self, day, hour, minute=0, second=0):
        return timezone.make_aware(
            datetime(2026, 8, day, hour, minute, second),
            timezone.get_current_timezone(),
        )

    def create_employee(
        self,
        *,
        employee_code="EMP001",
        username="employee_emp001",
        site=None,
    ):
        user = get_user_model().objects.create_user(
            username=username,
            first_name="Alice",
            last_name="Worker",
        )
        employee = Employee(
            user=user,
            employee_code=employee_code,
            department=self.department,
            shift=self.shift,
            factory_site=site or self.site,
            employment_start_date=date(2026, 8, 1),
        )
        employee.set_pin("1234")
        employee.save()
        return employee

    def assign_shift(self, shift):
        self.employee.shift = shift
        self.employee.save(update_fields=["shift", "updated_at"])

    def verify_client_session(self):
        session = self.client.session
        store_verified_employee_session(session, self.employee, self.token)
        session.save()

    def action_url(self, action):
        return reverse("attendance:action", args=[action])


@override_settings(PASSWORD_HASHERS=FAST_TEST_HASHERS)
class AttendanceWorkflowServiceTests(WorkflowFixtureMixin, TestCase):
    def test_clock_in_creates_attendance_session(self):
        attendance_session = clock_in(
            self.employee,
            self.token,
            timestamp=self.at(3, 6),
        )

        self.assertEqual(AttendanceSession.objects.count(), 1)
        self.assertEqual(attendance_session.status, AttendanceSession.Status.WORKING)

    def test_clock_in_creates_clock_in_event(self):
        attendance_session = clock_in(
            self.employee,
            self.token,
            timestamp=self.at(3, 6),
        )

        event = attendance_session.events.get()
        self.assertEqual(event.action, AttendanceEvent.Action.CLOCK_IN)

    def test_clock_in_uses_server_generated_time(self):
        server_time = self.at(3, 6, 2)
        with patch("attendance.services.timezone.now", return_value=server_time):
            attendance_session = clock_in(self.employee, self.token)

        self.assertEqual(attendance_session.clock_in_time, server_time)
        self.assertEqual(attendance_session.events.get().timestamp, server_time)

    def test_day_shift_work_date_is_clock_in_date(self):
        attendance_session = clock_in(
            self.employee,
            self.token,
            timestamp=self.at(3, 6),
        )

        self.assertEqual(attendance_session.work_date, date(2026, 8, 3))

    def test_overnight_shift_work_date_before_midnight_is_same_date(self):
        overnight_shift = Shift.objects.create(
            name="Night Shift",
            start_time=time(18),
            end_time=time(6),
        )
        self.assign_shift(overnight_shift)

        attendance_session = clock_in(
            self.employee,
            self.token,
            timestamp=self.at(3, 20),
        )

        self.assertEqual(attendance_session.work_date, date(2026, 8, 3))

    def test_overnight_activity_after_midnight_keeps_original_work_date(self):
        overnight_shift = Shift.objects.create(
            name="Night Shift",
            start_time=time(18),
            end_time=time(6),
        )
        self.assign_shift(overnight_shift)
        attendance_session = clock_in(
            self.employee,
            self.token,
            timestamp=self.at(3, 20),
        )

        start_break(
            self.employee,
            self.token,
            timestamp=self.at(4, 1),
        )
        attendance_session.refresh_from_db()

        self.assertEqual(attendance_session.work_date, date(2026, 8, 3))

    def test_on_time_arrival_is_not_late(self):
        attendance_session = clock_in(
            self.employee,
            self.token,
            timestamp=self.at(3, 6),
        )

        self.assertFalse(attendance_session.is_late)
        self.assertEqual(attendance_session.late_minutes, 0)

    def test_arrival_within_grace_period_is_not_late(self):
        attendance_session = clock_in(
            self.employee,
            self.token,
            timestamp=self.at(3, 6, 5),
        )

        self.assertFalse(attendance_session.is_late)
        self.assertEqual(attendance_session.late_minutes, 0)

    def test_late_arrival_counts_minutes_after_grace(self):
        attendance_session = clock_in(
            self.employee,
            self.token,
            timestamp=self.at(3, 6, 8),
        )

        self.assertTrue(attendance_session.is_late)
        self.assertEqual(attendance_session.late_minutes, 3)

    def test_second_clock_in_is_rejected_while_session_is_unfinished(self):
        clock_in(self.employee, self.token, timestamp=self.at(3, 6))

        with self.assertRaises(AttendanceActionError):
            clock_in(self.employee, self.token, timestamp=self.at(3, 6, 1))

        self.assertEqual(AttendanceSession.objects.count(), 1)

    def test_break_start_changes_status_to_on_break(self):
        clock_in(self.employee, self.token, timestamp=self.at(3, 6))

        attendance_session = start_break(
            self.employee,
            self.token,
            timestamp=self.at(3, 8),
        )

        self.assertEqual(attendance_session.status, AttendanceSession.Status.ON_BREAK)

    def test_break_start_creates_break_period(self):
        attendance_session = clock_in(
            self.employee,
            self.token,
            timestamp=self.at(3, 6),
        )

        start_break(self.employee, self.token, timestamp=self.at(3, 8))

        self.assertEqual(attendance_session.break_periods.count(), 1)
        self.assertFalse(attendance_session.break_periods.get().is_complete)

    def test_break_start_creates_break_start_event(self):
        attendance_session = clock_in(
            self.employee,
            self.token,
            timestamp=self.at(3, 6),
        )

        start_break(self.employee, self.token, timestamp=self.at(3, 8))

        self.assertTrue(
            attendance_session.events.filter(
                action=AttendanceEvent.Action.BREAK_START
            ).exists()
        )

    def test_break_start_before_clock_in_is_rejected(self):
        with self.assertRaises(AttendanceActionError):
            start_break(self.employee, self.token, timestamp=self.at(3, 8))

        self.assertEqual(BreakPeriod.objects.count(), 0)

    def test_second_break_start_is_rejected(self):
        clock_in(self.employee, self.token, timestamp=self.at(3, 6))
        start_break(self.employee, self.token, timestamp=self.at(3, 8))

        with self.assertRaises(AttendanceActionError):
            start_break(self.employee, self.token, timestamp=self.at(3, 8, 1))

        self.assertEqual(BreakPeriod.objects.count(), 1)

    def test_break_end_completes_open_break(self):
        clock_in(self.employee, self.token, timestamp=self.at(3, 6))
        start_break(self.employee, self.token, timestamp=self.at(3, 8))

        end_break(self.employee, self.token, timestamp=self.at(3, 8, 30))

        self.assertTrue(BreakPeriod.objects.get().is_complete)

    def test_break_end_calculates_duration(self):
        clock_in(self.employee, self.token, timestamp=self.at(3, 6))
        start_break(self.employee, self.token, timestamp=self.at(3, 8))

        end_break(self.employee, self.token, timestamp=self.at(3, 8, 30))

        self.assertEqual(BreakPeriod.objects.get().duration_minutes, 30)

    def test_break_end_changes_status_back_to_working(self):
        clock_in(self.employee, self.token, timestamp=self.at(3, 6))
        start_break(self.employee, self.token, timestamp=self.at(3, 8))

        attendance_session = end_break(
            self.employee,
            self.token,
            timestamp=self.at(3, 8, 30),
        )

        self.assertEqual(attendance_session.status, AttendanceSession.Status.WORKING)

    def test_break_end_creates_break_end_event(self):
        attendance_session = clock_in(
            self.employee,
            self.token,
            timestamp=self.at(3, 6),
        )
        start_break(self.employee, self.token, timestamp=self.at(3, 8))

        end_break(self.employee, self.token, timestamp=self.at(3, 8, 30))

        self.assertTrue(
            attendance_session.events.filter(
                action=AttendanceEvent.Action.BREAK_END
            ).exists()
        )

    def test_break_end_without_open_break_is_rejected(self):
        clock_in(self.employee, self.token, timestamp=self.at(3, 6))

        with self.assertRaises(AttendanceActionError):
            end_break(self.employee, self.token, timestamp=self.at(3, 8))

    def test_multiple_completed_breaks_are_supported(self):
        attendance_session = clock_in(
            self.employee,
            self.token,
            timestamp=self.at(3, 6),
        )
        start_break(self.employee, self.token, timestamp=self.at(3, 8))
        end_break(self.employee, self.token, timestamp=self.at(3, 8, 15))
        start_break(self.employee, self.token, timestamp=self.at(3, 10))
        end_break(self.employee, self.token, timestamp=self.at(3, 10, 20))

        self.assertEqual(attendance_session.break_periods.count(), 2)
        self.assertEqual(
            attendance_session.break_periods.filter(is_complete=True).count(),
            2,
        )

    def test_clock_out_while_on_break_is_rejected(self):
        clock_in(self.employee, self.token, timestamp=self.at(3, 6))
        start_break(self.employee, self.token, timestamp=self.at(3, 8))

        with self.assertRaises(AttendanceActionError):
            clock_out(self.employee, self.token, timestamp=self.at(3, 9))

    def test_clock_out_changes_status_to_completed(self):
        clock_in(self.employee, self.token, timestamp=self.at(3, 6))

        attendance_session = clock_out(
            self.employee,
            self.token,
            timestamp=self.at(3, 14),
        )

        self.assertEqual(attendance_session.status, AttendanceSession.Status.COMPLETED)

    def test_clock_out_marks_session_complete(self):
        clock_in(self.employee, self.token, timestamp=self.at(3, 6))

        attendance_session = clock_out(
            self.employee,
            self.token,
            timestamp=self.at(3, 14),
        )

        self.assertTrue(attendance_session.is_complete)

    def test_clock_out_creates_clock_out_event(self):
        attendance_session = clock_in(
            self.employee,
            self.token,
            timestamp=self.at(3, 6),
        )

        clock_out(self.employee, self.token, timestamp=self.at(3, 14))

        self.assertTrue(
            attendance_session.events.filter(
                action=AttendanceEvent.Action.CLOCK_OUT
            ).exists()
        )

    def test_clock_out_calculates_total_break_minutes(self):
        clock_in(self.employee, self.token, timestamp=self.at(3, 6))
        start_break(self.employee, self.token, timestamp=self.at(3, 8))
        end_break(self.employee, self.token, timestamp=self.at(3, 8, 30))

        attendance_session = clock_out(
            self.employee,
            self.token,
            timestamp=self.at(3, 14),
        )

        self.assertEqual(attendance_session.total_break_minutes, 30)

    def test_clock_out_calculates_total_work_minutes(self):
        clock_in(self.employee, self.token, timestamp=self.at(3, 6))
        start_break(self.employee, self.token, timestamp=self.at(3, 8))
        end_break(self.employee, self.token, timestamp=self.at(3, 8, 30))

        attendance_session = clock_out(
            self.employee,
            self.token,
            timestamp=self.at(3, 14),
        )

        self.assertEqual(attendance_session.total_work_minutes, 450)

    def test_total_work_minutes_cannot_be_negative(self):
        clock_in(self.employee, self.token, timestamp=self.at(3, 6))
        start_break(self.employee, self.token, timestamp=self.at(3, 6, 1))
        end_break(self.employee, self.token, timestamp=self.at(3, 8, 1))

        attendance_session = clock_out(
            self.employee,
            self.token,
            timestamp=self.at(3, 7),
        )

        self.assertEqual(attendance_session.total_work_minutes, 0)

    def test_second_clock_out_is_rejected(self):
        clock_in(self.employee, self.token, timestamp=self.at(3, 6))
        clock_out(self.employee, self.token, timestamp=self.at(3, 14))

        with self.assertRaises(AttendanceActionError):
            clock_out(self.employee, self.token, timestamp=self.at(3, 14, 1))

    def test_actions_on_completed_session_are_rejected(self):
        clock_in(self.employee, self.token, timestamp=self.at(3, 6))
        clock_out(self.employee, self.token, timestamp=self.at(3, 14))

        with self.assertRaises(AttendanceActionError):
            start_break(self.employee, self.token, timestamp=self.at(3, 14, 1))

    def test_employee_at_different_site_is_rejected(self):
        other_site = FactorySite.objects.create(name="Second Factory", code="SECOND")
        Employee.objects.filter(pk=self.employee.pk).update(factory_site=other_site)

        with self.assertRaises(AttendanceActionError):
            clock_in(self.employee, self.token, timestamp=self.at(3, 6))

    def test_invalid_token_is_rejected_during_action(self):
        self.token.is_active = False
        self.token.save(update_fields=["is_active"])

        with self.assertRaises(AttendanceActionError):
            clock_in(self.employee, self.token, timestamp=self.at(3, 6))

    def test_inactive_employee_is_rejected_during_action(self):
        Employee.objects.filter(pk=self.employee.pk).update(is_active=False)

        with self.assertRaises(AttendanceActionError):
            clock_in(self.employee, self.token, timestamp=self.at(3, 6))

    def test_inactive_linked_user_is_rejected_during_action(self):
        get_user_model().objects.filter(pk=self.employee.user_id).update(is_active=False)

        with self.assertRaises(AttendanceActionError):
            clock_in(self.employee, self.token, timestamp=self.at(3, 6))


@override_settings(PASSWORD_HASHERS=FAST_TEST_HASHERS)
class AttendanceWorkflowViewTests(WorkflowFixtureMixin, TestCase):
    def test_action_endpoint_rejects_get(self):
        self.verify_client_session()

        response = self.client.get(self.action_url("clock-in"))

        self.assertEqual(response.status_code, 405)

    def test_unknown_action_name_is_rejected(self):
        self.verify_client_session()

        response = self.client.post(self.action_url("not-real"), follow=True)

        self.assertContains(response, "Unknown attendance action.")
        self.assertEqual(AttendanceSession.objects.count(), 0)

    def test_action_endpoint_requires_verified_session(self):
        response = self.client.post(self.action_url("clock-in"))

        self.assertEqual(response.status_code, 403)
        self.assertEqual(AttendanceSession.objects.count(), 0)

    def test_clocking_panel_displays_only_valid_actions(self):
        self.verify_client_session()

        response = self.client.get(reverse("attendance:clocking"))

        self.assertContains(response, "Clock In")
        self.assertNotContains(response, "Start Break")
        self.assertNotContains(response, "Clock Out")

        clock_in(self.employee, self.token, timestamp=self.at(3, 6))
        response = self.client.get(reverse("attendance:clocking"))
        self.assertNotContains(response, ">Clock In<")
        self.assertContains(response, "Start Break")
        self.assertContains(response, "Clock Out")
        self.assertNotContains(response, "End Break")

    def test_completed_current_session_displays_no_actions(self):
        AttendanceSession.objects.create(
            employee=self.employee,
            shift=self.shift,
            factory_site=self.site,
            work_date=timezone.localdate(),
            clock_in_time=timezone.now() - timedelta(hours=8),
            clock_out_time=timezone.now(),
            status=AttendanceSession.Status.COMPLETED,
            total_work_minutes=480,
            is_complete=True,
        )
        self.verify_client_session()

        response = self.client.get(reverse("attendance:clocking"))

        self.assertContains(response, "Completed")
        self.assertContains(response, "No attendance actions are currently available")
        self.assertNotContains(response, ">Clock In<")

    def test_posted_employee_id_is_ignored(self):
        other_employee = self.create_employee(
            employee_code="EMP002",
            username="employee_emp002",
        )
        self.verify_client_session()

        self.client.post(
            self.action_url("clock-in"),
            {"employee_id": other_employee.pk},
        )

        attendance_session = AttendanceSession.objects.get()
        self.assertEqual(attendance_session.employee, self.employee)

    def test_clock_out_clears_verified_employee_session(self):
        self.verify_client_session()
        self.client.post(self.action_url("clock-in"))

        response = self.client.post(self.action_url("clock-out"))

        self.assertRedirects(
            response,
            reverse("attendance:clock_out_confirmation"),
        )
        self.assertNotIn(VERIFIED_SESSION_KEY, self.client.session)

    def test_clock_out_confirmation_does_not_expose_pin_hash(self):
        self.verify_client_session()
        self.client.post(self.action_url("clock-in"))

        response = self.client.post(self.action_url("clock-out"), follow=True)

        self.assertContains(response, "Clock-out complete")
        self.assertNotContains(response, self.employee.pin_hash)
        self.assertNotContains(response, "pin_hash")


@override_settings(PASSWORD_HASHERS=FAST_TEST_HASHERS)
class AttendanceHistoryTests(WorkflowFixtureMixin, TestCase):
    def setUp(self):
        super().setUp()
        user_model = get_user_model()
        self.staff_user = user_model.objects.create_user(
            username="supervisor",
            password="test-password",
            is_staff=True,
        )
        self.non_staff_user = user_model.objects.create_user(
            username="factory-user",
            password="test-password",
        )
        self.history_url = reverse(
            "attendance:employee_history",
            args=[self.employee.pk],
        )

    def create_completed_session(self, work_date):
        return AttendanceSession.objects.create(
            employee=self.employee,
            shift=self.shift,
            factory_site=self.site,
            work_date=work_date,
            clock_in_time=self.at(3, 6),
            clock_out_time=self.at(3, 14),
            status=AttendanceSession.Status.COMPLETED,
            total_work_minutes=480,
            is_complete=True,
        )

    def test_staff_attendance_history_returns_200(self):
        self.create_completed_session(date(2026, 8, 3))
        self.client.force_login(self.staff_user)

        response = self.client.get(self.history_url)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "3 Aug 2026")

    def test_non_staff_attendance_history_returns_403(self):
        self.client.force_login(self.non_staff_user)

        response = self.client.get(self.history_url)

        self.assertEqual(response.status_code, 403)

    def test_anonymous_attendance_history_redirects_to_login(self):
        response = self.client.get(self.history_url)

        self.assertRedirects(
            response,
            f"{reverse('accounts:login')}?next={self.history_url}",
        )

    def test_attendance_history_is_paginated_and_newest_first(self):
        for offset in range(21):
            self.create_completed_session(date(2026, 8, 3) - timedelta(days=offset))
        self.client.force_login(self.staff_user)

        response = self.client.get(self.history_url)

        self.assertTrue(response.context["is_paginated"])
        self.assertEqual(response.context["paginator"].num_pages, 2)
        self.assertEqual(
            response.context["attendance_sessions"][0].work_date,
            date(2026, 8, 3),
        )


@override_settings(PASSWORD_HASHERS=FAST_TEST_HASHERS)
class AttendanceConstraintAndAuditTests(WorkflowFixtureMixin, TestCase):
    def create_unfinished_session(self):
        return AttendanceSession.objects.create(
            employee=self.employee,
            shift=self.shift,
            factory_site=self.site,
            work_date=date(2026, 8, 3),
            clock_in_time=self.at(3, 6),
            status=AttendanceSession.Status.WORKING,
        )

    def test_constraint_prevents_duplicate_unfinished_sessions(self):
        self.create_unfinished_session()

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                self.create_unfinished_session()

        self.assertEqual(AttendanceSession.objects.count(), 1)

    def test_constraint_prevents_duplicate_open_breaks(self):
        attendance_session = self.create_unfinished_session()
        BreakPeriod.objects.create(
            attendance_session=attendance_session,
            start_time=self.at(3, 8),
        )

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                BreakPeriod.objects.create(
                    attendance_session=attendance_session,
                    start_time=self.at(3, 9),
                )

        self.assertEqual(BreakPeriod.objects.count(), 1)

    def test_attendance_event_cannot_be_updated(self):
        attendance_session = clock_in(
            self.employee,
            self.token,
            timestamp=self.at(3, 6),
        )
        event = attendance_session.events.get()
        event.notes = "Changed"

        with self.assertRaises(ValidationError):
            event.save()

    def test_attendance_event_cannot_be_deleted(self):
        attendance_session = clock_in(
            self.employee,
            self.token,
            timestamp=self.at(3, 6),
        )
        event = attendance_session.events.get()

        with self.assertRaises(ValidationError):
            event.delete()
