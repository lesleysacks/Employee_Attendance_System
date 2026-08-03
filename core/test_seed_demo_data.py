import io
import os
from datetime import date, time
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings
from django.utils import timezone

from attendance.models import AttendanceEvent, AttendanceSession, BreakPeriod
from attendance.services import determine_work_date
from core.management.commands.seed_demo_data import (
    DEFAULT_EMPLOYEE_PIN,
    DEFAULT_SUPERVISOR_PASSWORD,
    DEFAULT_SUPERVISOR_USERNAME,
    DEMO_MARKER,
    DEMO_SITE_CODE,
    DEMO_SUPERVISOR_EMAIL,
    DEMO_TOKEN_UUID,
)
from core.models import Department, FactoryAccessToken, FactorySite, Shift
from employees.models import Employee


FAST_TEST_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
DEMO_CODES = [f"EMP{index:03d}" for index in range(1, 11)]


@override_settings(PASSWORD_HASHERS=FAST_TEST_HASHERS)
class SeedDemoDataTests(TestCase):
    def setUp(self):
        self.output = io.StringIO()
        with patch.dict(os.environ, {}, clear=True):
            call_command("seed_demo_data", stdout=self.output)

    def demo_employees(self):
        return Employee.objects.filter(
            employee_code__in=DEMO_CODES,
            factory_site__code=DEMO_SITE_CODE,
        )

    def test_seed_creates_supervisor(self):
        self.assertTrue(
            get_user_model().objects.filter(
                username=DEFAULT_SUPERVISOR_USERNAME,
                email=DEMO_SUPERVISOR_EMAIL,
            ).exists()
        )

    def test_supervisor_is_staff_and_active(self):
        supervisor = get_user_model().objects.get(
            username=DEFAULT_SUPERVISOR_USERNAME
        )
        self.assertTrue(supervisor.is_staff)
        self.assertTrue(supervisor.is_superuser)
        self.assertTrue(supervisor.is_active)

    def test_default_supervisor_password_works_on_first_seed(self):
        supervisor = get_user_model().objects.get(
            username=DEFAULT_SUPERVISOR_USERNAME
        )
        self.assertTrue(supervisor.check_password(DEFAULT_SUPERVISOR_PASSWORD))

    def test_seed_creates_expected_departments(self):
        self.assertEqual(
            set(Department.objects.values_list("code", flat=True)),
            {"PROD", "PACK", "QC", "MAINT", "ADMIN"},
        )

    def test_seed_creates_expected_shifts(self):
        self.assertEqual(set(Shift.objects.values_list("name", flat=True)), {
            "Day Shift", "Night Shift"
        })
        day_shift = Shift.objects.get(name="Day Shift")
        self.assertEqual(day_shift.start_time, time(6))
        self.assertEqual(day_shift.end_time, time(18))
        self.assertEqual(day_shift.grace_period_minutes, 5)

    def test_night_shift_crosses_midnight(self):
        night_shift = Shift.objects.get(name="Night Shift")
        self.assertEqual(night_shift.start_time, time(18))
        self.assertEqual(night_shift.end_time, time(6))
        self.assertTrue(night_shift.crosses_midnight)

    def test_seed_creates_one_demo_factory_site(self):
        self.assertEqual(
            FactorySite.objects.filter(code=DEMO_SITE_CODE).count(), 1
        )
        self.assertEqual(
            FactorySite.objects.get(code=DEMO_SITE_CODE).name,
            "Demo Manufacturing Factory",
        )

    def test_seed_creates_ten_employees(self):
        self.assertEqual(self.demo_employees().count(), 10)
        self.assertEqual(
            list(self.demo_employees().order_by("employee_code").values_list(
                "employee_code", flat=True
            )),
            DEMO_CODES,
        )

    def test_employee_pins_are_hashed(self):
        for employee in self.demo_employees():
            self.assertNotEqual(employee.pin_hash, DEFAULT_EMPLOYEE_PIN)
            self.assertTrue(employee.pin_hash.startswith("md5$"))

    def test_shared_demo_pin_verifies(self):
        self.assertTrue(
            all(
                employee.check_pin(DEFAULT_EMPLOYEE_PIN)
                for employee in self.demo_employees()
            )
        )

    def test_employee_users_have_unusable_passwords(self):
        self.assertTrue(
            all(
                not employee.user.has_usable_password()
                for employee in self.demo_employees().select_related("user")
            )
        )

    def test_employee_users_are_active_and_pin_change_is_required(self):
        for employee in self.demo_employees().select_related("user"):
            self.assertTrue(employee.is_active)
            self.assertTrue(employee.user.is_active)
            self.assertTrue(employee.must_change_pin)

    def test_at_least_two_employees_are_assigned_to_night_shift(self):
        self.assertGreaterEqual(
            self.demo_employees().filter(shift__name="Night Shift").count(), 2
        )

    def test_seed_creates_a_currently_valid_access_token(self):
        token = FactoryAccessToken.objects.get(token=DEMO_TOKEN_UUID)
        self.assertTrue(token.is_valid)
        self.assertEqual(token.factory_site.code, DEMO_SITE_CODE)

    def test_seed_creates_expected_attendance_counts(self):
        sessions = AttendanceSession.objects.filter(employee__in=self.demo_employees())
        self.assertEqual(sessions.count(), 9)
        self.assertEqual(
            AttendanceEvent.objects.filter(attendance_session__in=sessions).count(),
            21,
        )
        self.assertEqual(
            BreakPeriod.objects.filter(attendance_session__in=sessions).count(), 4
        )

    def test_seed_creates_two_currently_working_employees(self):
        self.assertEqual(
            AttendanceSession.objects.filter(
                employee__in=self.demo_employees(),
                work_date=timezone.localdate(),
                status=AttendanceSession.Status.WORKING,
            ).count(),
            2,
        )

    def test_seed_creates_one_employee_on_break(self):
        session = AttendanceSession.objects.get(
            employee__in=self.demo_employees(),
            status=AttendanceSession.Status.ON_BREAK,
        )
        self.assertEqual(session.break_periods.filter(is_complete=False).count(), 1)

    def test_seed_creates_completed_sessions_with_consistent_breaks(self):
        one_break = AttendanceSession.objects.get(
            events__notes=f"{DEMO_MARKER} completed-one-break clock-in"
        )
        two_breaks = AttendanceSession.objects.get(
            events__notes=f"{DEMO_MARKER} completed-two-breaks clock-in"
        )
        self.assertTrue(one_break.is_complete)
        self.assertEqual(one_break.break_periods.count(), 1)
        self.assertEqual(one_break.total_break_minutes, 30)
        self.assertTrue(two_breaks.is_complete)
        self.assertEqual(two_breaks.break_periods.count(), 2)
        self.assertEqual(two_breaks.total_break_minutes, 45)

    def test_seed_creates_a_late_working_session(self):
        late_session = AttendanceSession.objects.get(
            events__notes=f"{DEMO_MARKER} working-late clock-in"
        )
        self.assertEqual(late_session.status, AttendanceSession.Status.WORKING)
        self.assertTrue(late_session.is_late)
        self.assertEqual(late_session.late_minutes, 17)

    def test_seed_creates_an_older_unfinished_session(self):
        session = AttendanceSession.objects.get(
            events__notes=f"{DEMO_MARKER} older-incomplete clock-in"
        )
        self.assertLess(session.work_date, timezone.localdate())
        self.assertFalse(session.is_complete)
        self.assertEqual(session.status, AttendanceSession.Status.INCOMPLETE)

    def test_seed_creates_duplicate_completed_sessions_for_review(self):
        employee = Employee.objects.get(employee_code="EMP009")
        sessions = list(
            AttendanceSession.objects.filter(employee=employee).order_by("clock_in_time")
        )
        self.assertEqual(len(sessions), 2)
        self.assertEqual(sessions[0].work_date, sessions[1].work_date)
        self.assertTrue(all(session.is_complete for session in sessions))

    def test_seed_creates_correct_overnight_work_date(self):
        session = AttendanceSession.objects.get(
            events__notes=f"{DEMO_MARKER} overnight-completed clock-in"
        )
        self.assertTrue(session.shift.crosses_midnight)
        self.assertEqual(
            session.work_date,
            determine_work_date(session.clock_in_time, session.shift),
        )
        self.assertGreater(session.clock_out_time.date(), session.clock_in_time.date())

    def test_two_active_employees_have_no_attendance_at_all(self):
        employee_codes_with_sessions = AttendanceSession.objects.filter(
            employee__in=self.demo_employees()
        ).values_list("employee__employee_code", flat=True)
        self.assertEqual(
            set(DEMO_CODES) - set(employee_codes_with_sessions),
            {"EMP006", "EMP007"},
        )

    def test_all_seeded_events_use_the_demo_marker(self):
        events = AttendanceEvent.objects.filter(
            attendance_session__employee__in=self.demo_employees()
        )
        self.assertTrue(events.exists())
        self.assertFalse(events.exclude(notes__startswith=DEMO_MARKER).exists())

    def test_rerunning_seed_does_not_duplicate_records(self):
        counts_before = {
            "departments": Department.objects.count(),
            "shifts": Shift.objects.count(),
            "sites": FactorySite.objects.count(),
            "employees": Employee.objects.count(),
            "sessions": AttendanceSession.objects.count(),
            "events": AttendanceEvent.objects.count(),
            "breaks": BreakPeriod.objects.count(),
            "tokens": FactoryAccessToken.objects.count(),
        }
        second_output = io.StringIO()
        with patch.dict(os.environ, {}, clear=True):
            call_command("seed_demo_data", stdout=second_output)
        counts_after = {
            "departments": Department.objects.count(),
            "shifts": Shift.objects.count(),
            "sites": FactorySite.objects.count(),
            "employees": Employee.objects.count(),
            "sessions": AttendanceSession.objects.count(),
            "events": AttendanceEvent.objects.count(),
            "breaks": BreakPeriod.objects.count(),
            "tokens": FactoryAccessToken.objects.count(),
        }
        self.assertEqual(counts_after, counts_before)
        self.assertIn("attendance sessions: created=0, reused=9", second_output.getvalue())

    def test_rerun_does_not_overwrite_changed_supervisor_password(self):
        supervisor = get_user_model().objects.get(
            username=DEFAULT_SUPERVISOR_USERNAME
        )
        supervisor.set_password("LocallyChangedPassword!")
        supervisor.save(update_fields=["password"])
        with patch.dict(os.environ, {}, clear=True):
            call_command("seed_demo_data", stdout=io.StringIO())
        supervisor.refresh_from_db()
        self.assertTrue(supervisor.check_password("LocallyChangedPassword!"))
        self.assertFalse(supervisor.check_password(DEFAULT_SUPERVISOR_PASSWORD))

    def test_password_reset_option_updates_supervisor_password(self):
        supervisor = get_user_model().objects.get(
            username=DEFAULT_SUPERVISOR_USERNAME
        )
        supervisor.set_password("LocallyChangedPassword!")
        supervisor.save(update_fields=["password"])
        with patch.dict(
            os.environ,
            {"DEMO_SUPERVISOR_PASSWORD": "ReplacementDemoPassword!"},
            clear=True,
        ):
            call_command(
                "seed_demo_data",
                reset_supervisor_password=True,
                stdout=io.StringIO(),
            )
        supervisor.refresh_from_db()
        self.assertTrue(supervisor.check_password("ReplacementDemoPassword!"))

    def test_pin_override_updates_existing_demo_employee_pins(self):
        with patch.dict(
            os.environ,
            {"DEMO_EMPLOYEE_PIN": "9876"},
            clear=True,
        ):
            call_command("seed_demo_data", stdout=io.StringIO())
        self.assertTrue(
            all(employee.check_pin("9876") for employee in self.demo_employees())
        )

    def test_reset_removes_and_recreates_demo_attendance(self):
        old_session_ids = set(AttendanceSession.objects.values_list("pk", flat=True))
        output = io.StringIO()
        with patch.dict(os.environ, {}, clear=True):
            call_command("seed_demo_data", reset=True, stdout=output)
        self.assertEqual(
            AttendanceSession.objects.filter(employee__in=self.demo_employees()).count(),
            9,
        )
        self.assertIn("Reset removed identifiable demo records", output.getvalue())
        self.assertTrue(old_session_ids)

    def test_reset_does_not_delete_unrelated_employee(self):
        user = get_user_model().objects.create_user(username="unrelated_employee")
        unrelated = Employee.objects.create(
            user=user,
            employee_code="SAFE001",
            department=Department.objects.get(code="PROD"),
            shift=Shift.objects.get(name="Day Shift"),
            factory_site=FactorySite.objects.get(code=DEMO_SITE_CODE),
            employment_start_date=date(2020, 1, 1),
            pin_hash="unrelated-hash",
        )
        with patch.dict(os.environ, {}, clear=True):
            call_command("seed_demo_data", reset=True, stdout=io.StringIO())
        unrelated.refresh_from_db()
        self.assertEqual(unrelated.employee_code, "SAFE001")

    def test_reset_does_not_delete_unrelated_supervisor(self):
        manager = get_user_model().objects.create_user(
            username="factory_manager",
            email="manager@example.com",
            is_staff=True,
        )
        with patch.dict(os.environ, {}, clear=True):
            call_command("seed_demo_data", reset=True, stdout=io.StringIO())
        self.assertTrue(get_user_model().objects.filter(pk=manager.pk).exists())

    def test_seed_output_does_not_contain_pin_hashes(self):
        output = self.output.getvalue()
        for pin_hash in self.demo_employees().values_list("pin_hash", flat=True):
            self.assertNotIn(pin_hash, output)

    def test_seed_output_includes_useful_demo_urls(self):
        output = self.output.getvalue()
        self.assertIn("http://127.0.0.1:8000/accounts/login/", output)
        self.assertIn("http://127.0.0.1:8000/attendance/entry/", output)
        self.assertIn("http://127.0.0.1:8000/attendance/tokens/", output)
        self.assertIn("http://127.0.0.1:8000/admin/core/factoryaccesstoken/", output)

    def test_seed_output_warns_credentials_are_demo_only(self):
        output = self.output.getvalue()
        self.assertIn("local demo only", output)
        self.assertIn("unsafe for production", output)
        self.assertIn("Employee PIN:", output)


@override_settings(PASSWORD_HASHERS=FAST_TEST_HASHERS)
class SeedDemoEnvironmentTests(TestCase):
    def test_environment_credentials_override_defaults(self):
        output = io.StringIO()
        with patch.dict(
            os.environ,
            {
                "DEMO_SUPERVISOR_USERNAME": "demo_manager",
                "DEMO_SUPERVISOR_PASSWORD": "EnvironmentPassword!",
                "DEMO_EMPLOYEE_PIN": "9876",
                "DEMO_BASE_URL": "http://192.168.1.102:8000/",
            },
            clear=True,
        ):
            call_command("seed_demo_data", stdout=output)
        supervisor = get_user_model().objects.get(username="demo_manager")
        self.assertTrue(supervisor.check_password("EnvironmentPassword!"))
        self.assertTrue(Employee.objects.get(employee_code="EMP001").check_pin("9876"))
        self.assertIn(
            "http://192.168.1.102:8000/attendance/entry/",
            output.getvalue(),
        )

    def test_invalid_pin_override_is_rejected_without_partial_data(self):
        with patch.dict(
            os.environ,
            {"DEMO_EMPLOYEE_PIN": "12345"},
            clear=True,
        ):
            with self.assertRaises(CommandError):
                call_command("seed_demo_data", stdout=io.StringIO())
        self.assertFalse(FactorySite.objects.filter(code=DEMO_SITE_CODE).exists())
