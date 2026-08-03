import csv
import io
from datetime import date, time, timedelta

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from attendance.models import AttendanceEvent, AttendanceSession, BreakPeriod
from attendance.services import clock_in
from core.models import Department, FactoryAccessToken, FactorySite, Shift
from employees.models import Employee

from .csv_utils import escape_csv_formula
from .templatetags.dashboard_extras import format_duration


FAST_TEST_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]


@override_settings(PASSWORD_HASHERS=FAST_TEST_HASHERS)
class DashboardTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.today = timezone.localdate()
        cls.now = timezone.now()
        cls.site = FactorySite.objects.create(name="Main Factory", code="MAIN")
        cls.site_two = FactorySite.objects.create(name="Second Factory", code="SECOND")
        cls.department = Department.objects.create(name="Production", code="PROD")
        cls.department_two = Department.objects.create(name="Packing", code="PACK")
        cls.shift = Shift.objects.create(
            name="Day Shift", start_time=time(6), end_time=time(18)
        )
        cls.shift_two = Shift.objects.create(
            name="Night Shift", start_time=time(18), end_time=time(6)
        )
        cls.staff = get_user_model().objects.create_user(
            username="supervisor", password="test", is_staff=True
        )
        cls.nonstaff = get_user_model().objects.create_user(
            username="ordinary", password="test"
        )

        cls.working = cls.make_employee("WORK01", "Alice", "Working")
        cls.on_break = cls.make_employee("BREAK01", "Bongi", "Breaker")
        cls.completed = cls.make_employee("DONE01", "Chris", "Complete")
        cls.late = cls.make_employee("LATE01", "Dina", "Delayed")
        cls.no_session = cls.make_employee("NONE01", "Evan", "Expected")
        cls.old_employee = cls.make_employee("OLD01", "Farai", "Old")
        cls.alternate = cls.make_employee(
            "ALT01",
            "Grace",
            "Alternate",
            site=cls.site_two,
            department=cls.department_two,
            shift=cls.shift_two,
        )
        cls.inactive = cls.make_employee("INACTIVE", "Ian", "Inactive")
        cls.inactive.is_active = False
        cls.inactive.save(update_fields=["is_active", "updated_at"])
        cls.inactive_user_employee = cls.make_employee("USEROFF", "Una", "Disabled")
        cls.inactive_user_employee.user.is_active = False
        cls.inactive_user_employee.user.save(update_fields=["is_active"])

        cls.working_session = cls.make_session(
            cls.working, AttendanceSession.Status.WORKING
        )
        cls.break_session = cls.make_session(
            cls.on_break, AttendanceSession.Status.ON_BREAK, break_minutes=35
        )
        cls.completed_session = cls.make_session(
            cls.completed,
            AttendanceSession.Status.COMPLETED,
            is_complete=True,
            work_minutes=507,
        )
        cls.late_session = cls.make_session(
            cls.late,
            AttendanceSession.Status.COMPLETED,
            is_complete=True,
            is_late=True,
            late_minutes=17,
        )
        cls.old_date = cls.today - timedelta(days=2)
        cls.old_session = cls.make_session(
            cls.old_employee,
            AttendanceSession.Status.WORKING,
            work_date=cls.old_date,
        )

    @classmethod
    def make_employee(
        cls,
        code,
        first,
        last,
        *,
        site=None,
        department=None,
        shift=None,
    ):
        user = get_user_model().objects.create_user(
            username=f"user_{code.lower()}", first_name=first, last_name=last
        )
        return Employee.objects.create(
            user=user,
            employee_code=code,
            department=department or cls.department,
            shift=shift or cls.shift,
            factory_site=site or cls.site,
            employment_start_date=date(2026, 1, 1),
            pin_hash="secret-pin-hash",
        )

    @classmethod
    def make_session(
        cls,
        employee,
        status,
        *,
        work_date=None,
        is_complete=False,
        is_late=False,
        late_minutes=0,
        break_minutes=0,
        work_minutes=0,
    ):
        clock_in = cls.now - timedelta(hours=9)
        return AttendanceSession.objects.create(
            employee=employee,
            shift=employee.shift,
            factory_site=employee.factory_site,
            work_date=work_date or cls.today,
            clock_in_time=clock_in,
            clock_out_time=clock_in + timedelta(hours=8) if is_complete else None,
            status=status,
            is_complete=is_complete,
            is_late=is_late,
            late_minutes=late_minutes,
            total_break_minutes=break_minutes,
            total_work_minutes=work_minutes,
        )

    def login_staff(self):
        self.client.force_login(self.staff)

    def dashboard(self, data=None):
        self.login_staff()
        return self.client.get(reverse("dashboard:home"), data or {})

    def register(self, data=None):
        self.login_staff()
        return self.client.get(reverse("dashboard:register"), data or {})

    # Permission coverage
    def test_anonymous_dashboard_redirects_to_login(self):
        response = self.client.get(reverse("dashboard:home"))
        self.assertRedirects(
            response,
            f"{reverse('accounts:login')}?next={reverse('dashboard:home')}",
        )

    def test_nonstaff_dashboard_returns_403(self):
        self.client.force_login(self.nonstaff)
        self.assertEqual(self.client.get(reverse("dashboard:home")).status_code, 403)

    def test_staff_dashboard_returns_200(self):
        self.assertEqual(self.dashboard().status_code, 200)

    def test_anonymous_register_redirects_to_login(self):
        response = self.client.get(reverse("dashboard:register"))
        self.assertEqual(response.status_code, 302)

    def test_nonstaff_register_returns_403(self):
        self.client.force_login(self.nonstaff)
        self.assertEqual(self.client.get(reverse("dashboard:register")).status_code, 403)

    def test_staff_register_returns_200(self):
        self.assertEqual(self.register().status_code, 200)

    def test_anonymous_csv_redirects_to_login(self):
        response = self.client.get(reverse("dashboard:register_export"))
        self.assertEqual(response.status_code, 302)

    def test_nonstaff_csv_returns_403(self):
        self.client.force_login(self.nonstaff)
        response = self.client.get(reverse("dashboard:register_export"))
        self.assertEqual(response.status_code, 403)

    # Summary coverage
    def test_dashboard_defaults_to_johannesburg_today(self):
        self.assertEqual(self.dashboard().context["selected_date"], timezone.localdate())

    def test_total_active_employees_count(self):
        self.assertEqual(self.dashboard().context["summary"].total_active_employees, 7)

    def test_clocked_in_count(self):
        self.assertEqual(self.dashboard().context["summary"].clocked_in, 4)

    def test_working_count(self):
        self.assertEqual(self.dashboard().context["summary"].working, 1)

    def test_on_break_count(self):
        self.assertEqual(self.dashboard().context["summary"].on_break, 1)

    def test_completed_count(self):
        self.assertEqual(self.dashboard().context["summary"].completed, 2)

    def test_late_count(self):
        self.assertEqual(self.dashboard().context["summary"].late, 1)

    def test_incomplete_count_includes_older_unfinished_session(self):
        response = self.dashboard({"date": self.old_date.isoformat()})
        self.assertEqual(response.context["summary"].incomplete, 1)

    def test_not_clocked_in_count(self):
        self.assertEqual(self.dashboard().context["summary"].not_clocked_in, 3)

    def test_inactive_employee_is_excluded(self):
        self.assertNotContains(self.dashboard(), "INACTIVE")

    def test_employee_with_inactive_user_is_excluded(self):
        self.assertNotContains(self.dashboard(), "USEROFF")

    def test_employee_with_inactive_department_is_excluded(self):
        self.department_two.is_active = False
        self.department_two.save(update_fields=["is_active"])
        self.assertNotContains(self.dashboard(), "ALT01")

    def test_employee_with_inactive_shift_is_excluded(self):
        self.shift_two.is_active = False
        self.shift_two.save(update_fields=["is_active"])
        self.assertNotContains(self.dashboard(), "ALT01")

    def test_employee_with_inactive_site_is_excluded(self):
        self.site_two.is_active = False
        self.site_two.save(update_fields=["is_active"])
        self.assertNotContains(self.dashboard(), "ALT01")

    # Filters and search
    def test_factory_site_filter(self):
        response = self.register({"factory_site": self.site_two.pk})
        self.assertContains(response, "ALT01")
        self.assertNotContains(response, "WORK01")
        self.assertEqual(response.context["summary"].not_clocked_in, 1)

    def test_department_filter(self):
        response = self.register({"department": self.department_two.pk})
        self.assertContains(response, "ALT01")
        self.assertNotContains(response, "WORK01")

    def test_shift_filter(self):
        response = self.register({"shift": self.shift_two.pk})
        self.assertContains(response, "ALT01")
        self.assertNotContains(response, "WORK01")

    def test_status_filter(self):
        response = self.register({"status": AttendanceSession.Status.COMPLETED})
        self.assertContains(response, "DONE01")
        self.assertContains(response, "LATE01")
        self.assertNotContains(response, "WORK01")

    def test_late_status_filter(self):
        response = self.register({"late_status": "late"})
        self.assertContains(response, "LATE01")
        self.assertNotContains(response, "DONE01")

    def test_on_time_filter_excludes_employees_without_sessions(self):
        response = self.register({"late_status": "on_time"})
        self.assertContains(response, "DONE01")
        self.assertNotContains(response, "NONE01")

    def test_employee_code_search(self):
        response = self.register({"q": "work01"})
        self.assertContains(response, "WORK01")
        self.assertNotContains(response, "BREAK01")

    def test_first_name_search(self):
        response = self.register({"q": "Bongi"})
        self.assertContains(response, "BREAK01")
        self.assertNotContains(response, "WORK01")

    def test_last_name_search(self):
        response = self.register({"q": "Complete"})
        self.assertContains(response, "DONE01")
        self.assertNotContains(response, "WORK01")

    def test_invalid_date_shows_error_and_falls_back_safely(self):
        response = self.register({"date": "not-a-date"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["selected_date"], timezone.localdate())
        self.assertContains(response, "Enter a valid date")

    # Register display and behavior
    def test_register_displays_not_clocked_in_employee(self):
        response = self.register({"q": "NONE01"})
        self.assertContains(response, "Not clocked in")

    def test_register_displays_completed_session(self):
        response = self.register({"q": "DONE01"})
        self.assertContains(response, "Completed")

    def test_register_displays_active_break(self):
        response = self.register({"q": "BREAK01"})
        self.assertContains(response, "On break")
        self.assertContains(response, "35m")

    def test_register_displays_late_minutes(self):
        response = self.register({"q": "LATE01"})
        self.assertContains(response, "17m")

    def test_duration_filter_formats_hours_and_minutes(self):
        self.assertEqual(format_duration(507), "8h 27m")

    def test_duration_filter_handles_whole_hours(self):
        self.assertEqual(format_duration(480), "8h")

    def test_multiple_sessions_show_needs_review_and_all_links(self):
        duplicate = self.make_session(
            self.completed,
            AttendanceSession.Status.COMPLETED,
            is_complete=True,
        )
        response = self.register({"q": "DONE01"})
        self.assertContains(response, "Needs review")
        self.assertContains(response, reverse("dashboard:session_detail", args=[duplicate.pk]))
        self.assertContains(
            response,
            reverse("dashboard:session_detail", args=[self.completed_session.pk]),
        )

    def test_daily_register_is_paginated(self):
        for index in range(15):
            self.make_employee(f"MORE{index:02}", f"Person{index}", "Extra")
        response = self.register()
        self.assertTrue(response.context["is_paginated"])
        self.assertEqual(len(response.context["register_rows"]), 20)

    def test_register_query_count_is_not_per_employee(self):
        for index in range(8):
            self.make_employee(f"QUERY{index:02}", f"Query{index}", "Tester")
        self.login_staff()
        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(reverse("dashboard:register"))
            self.assertEqual(response.status_code, 200)
        self.assertLessEqual(len(queries), 12)

    # Session detail
    def test_session_detail_is_anonymous_protected(self):
        response = self.client.get(
            reverse("dashboard:session_detail", args=[self.completed_session.pk])
        )
        self.assertEqual(response.status_code, 302)

    def test_session_detail_returns_403_for_nonstaff(self):
        self.client.force_login(self.nonstaff)
        response = self.client.get(
            reverse("dashboard:session_detail", args=[self.completed_session.pk])
        )
        self.assertEqual(response.status_code, 403)

    def test_session_detail_returns_200_for_staff(self):
        self.login_staff()
        response = self.client.get(
            reverse("dashboard:session_detail", args=[self.completed_session.pk])
        )
        self.assertEqual(response.status_code, 200)

    def test_session_detail_events_are_chronological(self):
        later = self.now - timedelta(hours=1)
        earlier = self.now - timedelta(hours=2)
        AttendanceEvent.objects.create(
            attendance_session=self.completed_session,
            employee=self.completed,
            action=AttendanceEvent.Action.CLOCK_OUT,
            timestamp=later,
            factory_site=self.site,
        )
        AttendanceEvent.objects.create(
            attendance_session=self.completed_session,
            employee=self.completed,
            action=AttendanceEvent.Action.CLOCK_IN,
            timestamp=earlier,
            factory_site=self.site,
        )
        self.login_staff()
        response = self.client.get(
            reverse("dashboard:session_detail", args=[self.completed_session.pk])
        )
        events = list(response.context["attendance_session"].events.all())
        self.assertEqual([event.timestamp for event in events], [earlier, later])

    def test_session_detail_displays_break_periods(self):
        start = self.now - timedelta(hours=3)
        BreakPeriod.objects.create(
            attendance_session=self.completed_session,
            start_time=start,
            end_time=start + timedelta(minutes=27),
            duration_minutes=27,
            is_complete=True,
        )
        self.login_staff()
        response = self.client.get(
            reverse("dashboard:session_detail", args=[self.completed_session.pk])
        )
        self.assertContains(response, "27m")

    def test_session_detail_does_not_expose_pin_hash(self):
        self.login_staff()
        response = self.client.get(
            reverse("dashboard:session_detail", args=[self.completed_session.pk])
        )
        self.assertNotContains(response, "secret-pin-hash")
        self.assertNotContains(response, "pin_hash")

    def test_session_detail_does_not_expose_access_token_uuid(self):
        token = FactoryAccessToken.objects.create(
            factory_site=self.site,
            valid_from=self.now - timedelta(hours=1),
            expires_at=self.now + timedelta(hours=1),
        )
        AttendanceEvent.objects.create(
            attendance_session=self.completed_session,
            employee=self.completed,
            action=AttendanceEvent.Action.CLOCK_IN,
            timestamp=self.now,
            factory_site=self.site,
            access_token=token,
        )
        self.login_staff()
        response = self.client.get(
            reverse("dashboard:session_detail", args=[self.completed_session.pk])
        )
        self.assertNotContains(response, str(token.token))

    def test_session_detail_displays_ip_and_truncates_user_agent(self):
        long_agent = "Browser/1.0 " + ("x" * 180)
        AttendanceEvent.objects.create(
            attendance_session=self.completed_session,
            employee=self.completed,
            action=AttendanceEvent.Action.CLOCK_IN,
            timestamp=self.now,
            factory_site=self.site,
            ip_address="192.0.2.10",
            user_agent=long_agent,
        )
        self.login_staff()
        response = self.client.get(
            reverse("dashboard:session_detail", args=[self.completed_session.pk])
        )
        self.assertContains(response, "192.0.2.10")
        self.assertContains(response, "…")

    # CSV
    def test_staff_csv_returns_csv_response(self):
        self.login_staff()
        response = self.client.get(reverse("dashboard:register_export"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "text/csv; charset=utf-8")

    def test_csv_applies_date_filter(self):
        self.login_staff()
        response = self.client.get(
            reverse("dashboard:register_export"), {"date": self.old_date.isoformat()}
        )
        self.assertIn(self.old_date.isoformat(), response.content.decode())
        self.assertIn("OLD01", response.content.decode())

    def test_csv_applies_factory_site_filter(self):
        self.login_staff()
        response = self.client.get(
            reverse("dashboard:register_export"), {"factory_site": self.site_two.pk}
        )
        content = response.content.decode()
        self.assertIn("ALT01", content)
        self.assertNotIn("WORK01", content)

    def test_csv_contains_expected_headers(self):
        self.login_staff()
        response = self.client.get(reverse("dashboard:register_export"))
        headers = next(csv.reader(io.StringIO(response.content.decode())))
        self.assertEqual(
            headers,
            [
                "Work Date", "Employee Code", "Employee Name", "Department",
                "Shift", "Factory Site", "Status", "Clock In", "Clock Out",
                "Late", "Late Minutes", "Break Minutes", "Work Minutes",
                "Record Health",
            ],
        )

    def test_csv_does_not_contain_sensitive_values(self):
        self.login_staff()
        response = self.client.get(reverse("dashboard:register_export"))
        content = response.content.decode()
        self.assertNotIn("secret-pin-hash", content)
        self.assertNotIn("pin_hash", content)
        self.assertNotIn("user_agent", content)

    def test_csv_prevents_formula_injection(self):
        self.no_session.employee_code = "=2+2"
        self.no_session.save(update_fields=["employee_code", "updated_at"])
        self.login_staff()
        response = self.client.get(reverse("dashboard:register_export"))
        rows = list(csv.reader(io.StringIO(response.content.decode())))
        formula_row = next(row for row in rows if "2+2" in row[1])
        self.assertEqual(formula_row[1], "'=2+2")

    def test_formula_escape_handles_all_dangerous_prefixes(self):
        self.assertEqual(escape_csv_formula("+SUM(A1)"), "'+SUM(A1)")
        self.assertEqual(escape_csv_formula("-1"), "'-1")
        self.assertEqual(escape_csv_formula("@cmd"), "'@cmd")

    def test_csv_filename_includes_selected_date(self):
        self.login_staff()
        response = self.client.get(
            reverse("dashboard:register_export"), {"date": self.old_date.isoformat()}
        )
        self.assertIn(
            f"attendance-register-{self.old_date.isoformat()}.csv",
            response["Content-Disposition"],
        )

    # Regression and immutability
    def test_existing_clock_in_workflow_remains_functional(self):
        employee = self.make_employee("FLOW01", "Flow", "Worker")
        token = FactoryAccessToken.objects.create(
            factory_site=self.site,
            valid_from=self.now - timedelta(hours=1),
            expires_at=self.now + timedelta(hours=1),
        )
        attendance_session = clock_in(employee, token, timestamp=self.now)
        self.assertEqual(attendance_session.status, AttendanceSession.Status.WORKING)
        self.assertTrue(attendance_session.events.filter(action="CLOCK_IN").exists())

    def test_dashboard_viewing_does_not_mutate_attendance(self):
        before = AttendanceSession.objects.values_list(
            "pk", "status", "updated_at"
        ).order_by("pk")
        before = list(before)
        self.dashboard({"date": self.old_date.isoformat()})
        after = list(
            AttendanceSession.objects.values_list("pk", "status", "updated_at").order_by(
                "pk"
            )
        )
        self.assertEqual(after, before)
