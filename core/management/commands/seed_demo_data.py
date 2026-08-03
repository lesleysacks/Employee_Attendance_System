import os
import re
import uuid
from collections import defaultdict
from datetime import date, datetime, time, timedelta

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from attendance.models import AttendanceEvent, AttendanceSession, BreakPeriod
from attendance.services import determine_work_date
from core.demo_urls import build_demo_absolute_url
from core.models import Department, FactoryAccessToken, FactorySite, Shift
from employees.models import Employee


DEMO_MARKER = "[DEMO_SEED_V1]"
DEMO_SITE_CODE = "DMF01"
DEMO_TOKEN_UUID = uuid.UUID("d30f4f3d-1837-50d8-a72b-c736b94c1187")
DEMO_SUPERVISOR_EMAIL = "supervisor@demo.invalid"
DEFAULT_SUPERVISOR_USERNAME = "supervisor"
DEFAULT_SUPERVISOR_PASSWORD = "DemoPass123!"
DEFAULT_EMPLOYEE_PIN = "1234"

DEPARTMENTS = (
    ("PROD", "Production"),
    ("PACK", "Packing"),
    ("QC", "Quality Control"),
    ("MAINT", "Maintenance"),
    ("ADMIN", "Administration"),
)

SHIFTS = (
    {
        "name": "Day Shift",
        "start_time": time(6),
        "end_time": time(18),
        "grace_period_minutes": 5,
    },
    {
        "name": "Night Shift",
        "start_time": time(18),
        "end_time": time(6),
        "grace_period_minutes": 5,
    },
)

EMPLOYEES = (
    ("EMP001", "Thandi", "Mokoena", "PROD", "Day Shift"),
    ("EMP002", "Sipho", "Dlamini", "PROD", "Day Shift"),
    ("EMP003", "Naledi", "Khumalo", "PACK", "Day Shift"),
    ("EMP004", "Kagiso", "Molefe", "PACK", "Day Shift"),
    ("EMP005", "Lerato", "Ndlovu", "QC", "Day Shift"),
    ("EMP006", "Ayanda", "Zwane", "QC", "Day Shift"),
    ("EMP007", "Musa", "Mthembu", "MAINT", "Day Shift"),
    ("EMP008", "Zanele", "Sithole", "ADMIN", "Day Shift"),
    ("EMP009", "Tshepo", "Mahlangu", "MAINT", "Night Shift"),
    ("EMP010", "Nandi", "Cele", "PROD", "Night Shift"),
)


class Command(BaseCommand):
    help = "Create or reset the local factory-attendance demonstration dataset."

    def add_arguments(self, parser):
        parser.add_argument(
            "--reset",
            action="store_true",
            help="Remove identifiable demo records and recreate a fresh dataset.",
        )
        parser.add_argument(
            "--reset-supervisor-password",
            action="store_true",
            help="Set the demo supervisor password to the configured demo value.",
        )

    def handle(self, *args, **options):
        self.counts = defaultdict(lambda: {"created": 0, "reused": 0})
        username, password, password_source, pin, pin_source = self._credentials()

        with transaction.atomic():
            if options["reset"]:
                removed = self._reset_demo_data()
                self.stdout.write(
                    self.style.WARNING(
                        "Reset removed identifiable demo records: "
                        + ", ".join(
                            f"{name}={count}" for name, count in removed.items()
                        )
                    )
                )

            site = self._ensure_site()
            departments = self._ensure_departments()
            shifts = self._ensure_shifts()
            supervisor, password_was_set = self._ensure_supervisor(
                username,
                password,
                reset_password=options["reset_supervisor_password"],
            )
            employees = self._ensure_employees(
                site,
                departments,
                shifts,
                pin,
            )
            access_token = self._ensure_access_token(site)
            self._ensure_attendance(employees, access_token)

        self._write_summary(
            supervisor=supervisor,
            password=password,
            password_source=password_source,
            password_was_set=password_was_set,
            pin=pin,
            pin_source=pin_source,
            access_token=access_token,
        )

    def _credentials(self):
        password_from_environment = "DEMO_SUPERVISOR_PASSWORD" in os.environ
        pin_from_environment = "DEMO_EMPLOYEE_PIN" in os.environ
        username = os.getenv(
            "DEMO_SUPERVISOR_USERNAME", DEFAULT_SUPERVISOR_USERNAME
        ).strip()
        password = os.getenv(
            "DEMO_SUPERVISOR_PASSWORD", DEFAULT_SUPERVISOR_PASSWORD
        )
        pin = os.getenv("DEMO_EMPLOYEE_PIN", DEFAULT_EMPLOYEE_PIN)
        if not username:
            raise CommandError("DEMO_SUPERVISOR_USERNAME cannot be empty.")
        if not password:
            raise CommandError("DEMO_SUPERVISOR_PASSWORD cannot be empty.")
        if not re.fullmatch(r"[0-9]{4}", pin or ""):
            raise CommandError("DEMO_EMPLOYEE_PIN must contain exactly four digits.")
        return (
            username,
            password,
            "environment override" if password_from_environment else "default",
            pin,
            "environment override" if pin_from_environment else "default",
        )

    def _track(self, model_name, created):
        key = "created" if created else "reused"
        self.counts[model_name][key] += 1

    def _ensure_site(self):
        site, created = FactorySite.objects.get_or_create(
            code=DEMO_SITE_CODE,
            defaults={"name": "Demo Manufacturing Factory", "is_active": True},
        )
        if not created and site.name != "Demo Manufacturing Factory":
            raise CommandError(
                f"Factory-site code {DEMO_SITE_CODE} is already used by non-demo data."
            )
        if not site.is_active:
            site.is_active = True
            site.save(update_fields=["is_active", "updated_at"])
        self._track("factory sites", created)
        return site

    def _ensure_departments(self):
        departments = {}
        for code, name in DEPARTMENTS:
            department, created = Department.objects.get_or_create(
                code=code,
                defaults={"name": name, "is_active": True},
            )
            if not created and department.name != name:
                raise CommandError(
                    f"Department code {code} is already used by non-demo data."
                )
            if not department.is_active:
                department.is_active = True
                department.save(update_fields=["is_active", "updated_at"])
            departments[code] = department
            self._track("departments", created)
        return departments

    def _ensure_shifts(self):
        shifts = {}
        for definition in SHIFTS:
            name = definition["name"]
            shift, created = Shift.objects.get_or_create(
                name=name,
                defaults={**definition, "is_active": True},
            )
            if not created:
                changed_fields = []
                for field in (
                    "start_time",
                    "end_time",
                    "grace_period_minutes",
                    "is_active",
                ):
                    expected = definition.get(field, True)
                    if getattr(shift, field) != expected:
                        setattr(shift, field, expected)
                        changed_fields.append(field)
                if changed_fields:
                    shift.save(update_fields=[*changed_fields, "updated_at"])
            shifts[name] = shift
            self._track("shifts", created)
        return shifts

    def _ensure_supervisor(self, username, password, reset_password=False):
        user_model = get_user_model()
        supervisor, created = user_model.objects.get_or_create(
            username=username,
            defaults={
                "first_name": "Demo",
                "last_name": "Supervisor",
                "email": DEMO_SUPERVISOR_EMAIL,
                "is_staff": True,
                "is_superuser": True,
                "is_active": True,
            },
        )
        if not created and supervisor.email != DEMO_SUPERVISOR_EMAIL:
            raise CommandError(
                f"Username {username!r} is already used by a non-demo account."
            )

        changed_fields = []
        for field, value in (
            ("first_name", "Demo"),
            ("last_name", "Supervisor"),
            ("email", DEMO_SUPERVISOR_EMAIL),
            ("is_staff", True),
            ("is_superuser", True),
            ("is_active", True),
        ):
            if getattr(supervisor, field) != value:
                setattr(supervisor, field, value)
                changed_fields.append(field)

        password_was_set = created or reset_password
        if password_was_set:
            supervisor.set_password(password)
            changed_fields.append("password")
        if changed_fields:
            supervisor.save(update_fields=list(dict.fromkeys(changed_fields)))
        self._track("supervisors", created)
        return supervisor, password_was_set

    def _ensure_employees(self, site, departments, shifts, pin):
        user_model = get_user_model()
        employees = {}
        today = timezone.localdate()
        for index, (code, first, last, department_code, shift_name) in enumerate(
            EMPLOYEES
        ):
            username = f"demo_{code.lower()}"
            employee = Employee.objects.select_related("user").filter(
                employee_code=code
            ).first()
            if employee and (
                employee.user.username != username
                or employee.factory_site.code != DEMO_SITE_CODE
            ):
                raise CommandError(
                    f"Employee code {code} is already used by non-demo data."
                )

            user = employee.user if employee else user_model.objects.filter(
                username=username
            ).first()
            expected_email = f"{code.lower()}@demo.invalid"
            if user and not employee and user.email != expected_email:
                raise CommandError(
                    f"Username {username!r} is already used by a non-demo account."
                )
            user_created = user is None
            if user_created:
                user = user_model(username=username)

            user.first_name = first
            user.last_name = last
            user.email = expected_email
            user.is_active = True
            if not user.has_usable_password():
                pass
            else:
                user.set_unusable_password()
            user.save()

            employee_created = employee is None
            if employee_created:
                employee = Employee(employee_code=code, user=user)
            if employee_created or not employee.check_pin(pin):
                employee.set_pin(pin)
            employee.user = user
            employee.department = departments[department_code]
            employee.shift = shifts[shift_name]
            employee.factory_site = site
            employee.phone_number = f"+27 10 555 {1000 + index:04d}"
            employee.must_change_pin = True
            employee.is_active = True
            employee.employment_start_date = today - timedelta(
                days=730 + (index * 37)
            )
            employee.save()
            employees[code] = employee
            self._track("employee users", user_created)
            self._track("employees", employee_created)
        return employees

    def _ensure_access_token(self, site):
        now = timezone.now()
        access_token, created = FactoryAccessToken.objects.update_or_create(
            token=DEMO_TOKEN_UUID,
            defaults={
                "factory_site": site,
                "valid_from": now - timedelta(hours=1),
                "expires_at": now + timedelta(hours=24),
                "is_active": True,
            },
        )
        self._track("QR tokens", created)
        return access_token

    @staticmethod
    def _at(work_date, hour, minute=0, *, day_offset=0):
        local_zone = timezone.get_current_timezone()
        value = datetime.combine(
            work_date + timedelta(days=day_offset),
            time(hour, minute),
        )
        return timezone.make_aware(value, local_zone)

    def _ensure_session(
        self,
        scenario,
        employee,
        access_token,
        *,
        work_date,
        clock_in,
        status,
        clock_out=None,
        is_late=False,
        late_minutes=0,
        breaks=(),
    ):
        marker = f"{DEMO_MARKER} {scenario}"
        existing_event = AttendanceEvent.objects.select_related(
            "attendance_session"
        ).filter(notes=f"{marker} clock-in").first()
        if existing_event:
            self._track("attendance sessions", False)
            return existing_event.attendance_session

        completed_breaks = [item for item in breaks if item[1] is not None]
        total_break_minutes = sum(
            int((end - start).total_seconds() // 60)
            for start, end in completed_breaks
        )
        is_complete = status == AttendanceSession.Status.COMPLETED
        total_work_minutes = 0
        if is_complete and clock_out:
            total_work_minutes = max(
                0,
                int((clock_out - clock_in).total_seconds() // 60)
                - total_break_minutes,
            )

        attendance_session = AttendanceSession.objects.create(
            employee=employee,
            shift=employee.shift,
            factory_site=employee.factory_site,
            work_date=work_date,
            clock_in_time=clock_in,
            clock_out_time=clock_out,
            status=status,
            is_late=is_late,
            late_minutes=late_minutes,
            total_break_minutes=total_break_minutes,
            total_work_minutes=total_work_minutes,
            is_complete=is_complete,
        )
        AttendanceEvent.objects.create(
            attendance_session=attendance_session,
            employee=employee,
            action=AttendanceEvent.Action.CLOCK_IN,
            timestamp=clock_in,
            factory_site=employee.factory_site,
            access_token=access_token,
            notes=f"{marker} clock-in",
        )
        for break_number, (start, end) in enumerate(breaks, start=1):
            is_break_complete = end is not None
            duration = (
                int((end - start).total_seconds() // 60)
                if is_break_complete
                else 0
            )
            BreakPeriod.objects.create(
                attendance_session=attendance_session,
                start_time=start,
                end_time=end,
                duration_minutes=duration,
                is_complete=is_break_complete,
            )
            AttendanceEvent.objects.create(
                attendance_session=attendance_session,
                employee=employee,
                action=AttendanceEvent.Action.BREAK_START,
                timestamp=start,
                factory_site=employee.factory_site,
                access_token=access_token,
                notes=f"{marker} break-{break_number}-start",
            )
            if end:
                AttendanceEvent.objects.create(
                    attendance_session=attendance_session,
                    employee=employee,
                    action=AttendanceEvent.Action.BREAK_END,
                    timestamp=end,
                    factory_site=employee.factory_site,
                    access_token=access_token,
                    notes=f"{marker} break-{break_number}-end",
                )
        if clock_out:
            AttendanceEvent.objects.create(
                attendance_session=attendance_session,
                employee=employee,
                action=AttendanceEvent.Action.CLOCK_OUT,
                timestamp=clock_out,
                factory_site=employee.factory_site,
                access_token=access_token,
                notes=f"{marker} clock-out",
            )
        self._track("attendance sessions", True)
        return attendance_session

    def _ensure_attendance(self, employees, access_token):
        today = timezone.localdate()
        old_date = today - timedelta(days=2)
        duplicate_date = today - timedelta(days=3)
        overnight_date = today - timedelta(days=1)

        self._ensure_session(
            "working-on-time",
            employees["EMP001"],
            access_token,
            work_date=today,
            clock_in=self._at(today, 6, 2),
            status=AttendanceSession.Status.WORKING,
        )
        self._ensure_session(
            "working-late",
            employees["EMP002"],
            access_token,
            work_date=today,
            clock_in=self._at(today, 6, 22),
            status=AttendanceSession.Status.WORKING,
            is_late=True,
            late_minutes=17,
        )
        self._ensure_session(
            "on-break",
            employees["EMP003"],
            access_token,
            work_date=today,
            clock_in=self._at(today, 6, 1),
            status=AttendanceSession.Status.ON_BREAK,
            breaks=((self._at(today, 10), None),),
        )
        self._ensure_session(
            "completed-one-break",
            employees["EMP004"],
            access_token,
            work_date=today,
            clock_in=self._at(today, 6),
            clock_out=self._at(today, 15),
            status=AttendanceSession.Status.COMPLETED,
            breaks=((self._at(today, 10), self._at(today, 10, 30)),),
        )
        self._ensure_session(
            "completed-two-breaks",
            employees["EMP005"],
            access_token,
            work_date=today,
            clock_in=self._at(today, 6),
            clock_out=self._at(today, 17),
            status=AttendanceSession.Status.COMPLETED,
            breaks=(
                (self._at(today, 9), self._at(today, 9, 15)),
                (self._at(today, 12), self._at(today, 12, 30)),
            ),
        )
        self._ensure_session(
            "older-incomplete",
            employees["EMP008"],
            access_token,
            work_date=old_date,
            clock_in=self._at(old_date, 6, 3),
            status=AttendanceSession.Status.INCOMPLETE,
        )
        self._ensure_session(
            "duplicate-a",
            employees["EMP009"],
            access_token,
            work_date=duplicate_date,
            clock_in=self._at(duplicate_date, 18),
            clock_out=self._at(duplicate_date, 22),
            status=AttendanceSession.Status.COMPLETED,
        )
        self._ensure_session(
            "duplicate-b",
            employees["EMP009"],
            access_token,
            work_date=duplicate_date,
            clock_in=self._at(duplicate_date, 23),
            clock_out=self._at(duplicate_date, 3, day_offset=1),
            status=AttendanceSession.Status.COMPLETED,
        )
        overnight_clock_in = self._at(overnight_date, 18, 2)
        overnight_work_date = determine_work_date(
            overnight_clock_in,
            employees["EMP010"].shift,
        )
        self._ensure_session(
            "overnight-completed",
            employees["EMP010"],
            access_token,
            work_date=overnight_work_date,
            clock_in=overnight_clock_in,
            clock_out=self._at(overnight_date, 2, day_offset=1),
            status=AttendanceSession.Status.COMPLETED,
        )

    def _demo_employees(self):
        expected_usernames = [f"demo_emp{index:03d}" for index in range(1, 11)]
        return Employee.objects.filter(
            employee_code__in=[item[0] for item in EMPLOYEES],
            user__username__in=expected_usernames,
            factory_site__code=DEMO_SITE_CODE,
        )

    def _reset_demo_data(self):
        removed = {}
        demo_employees = self._demo_employees()
        user_ids = list(demo_employees.values_list("user_id", flat=True))
        demo_sessions = AttendanceSession.objects.filter(employee__in=demo_employees)
        # The employee/session markers make this scope safe. This also removes
        # actions performed interactively with demo employees after seeding.
        removed["events"] = AttendanceEvent.objects.filter(
            attendance_session__in=demo_sessions
        ).delete()[0]
        removed["breaks"] = BreakPeriod.objects.filter(
            attendance_session__in=demo_sessions
        ).delete()[0]
        removed["sessions"] = demo_sessions.delete()[0]
        removed["tokens"] = FactoryAccessToken.objects.filter(
            token=DEMO_TOKEN_UUID,
            factory_site__code=DEMO_SITE_CODE,
        ).delete()[0]
        removed["employees"] = demo_employees.delete()[0]
        removed["employee users"] = get_user_model().objects.filter(
            pk__in=user_ids
        ).delete()[0]
        removed["supervisors"] = get_user_model().objects.filter(
            email=DEMO_SUPERVISOR_EMAIL,
            first_name="Demo",
            last_name="Supervisor",
        ).delete()[0]

        for name, _ in DEPARTMENTS:
            department = Department.objects.filter(code=name).first()
            if department and not Employee.objects.filter(
                department=department
            ).exists():
                department.delete()
        for definition in SHIFTS:
            shift = Shift.objects.filter(name=definition["name"]).first()
            if shift and not (
                Employee.objects.filter(shift=shift).exists()
                or AttendanceSession.objects.filter(shift=shift).exists()
            ):
                shift.delete()
        site = FactorySite.objects.filter(
            code=DEMO_SITE_CODE,
            name="Demo Manufacturing Factory",
        ).first()
        if site and not (
            Employee.objects.filter(factory_site=site).exists()
            or AttendanceSession.objects.filter(factory_site=site).exists()
            or AttendanceEvent.objects.filter(factory_site=site).exists()
            or FactoryAccessToken.objects.filter(factory_site=site).exists()
        ):
            site.delete()
        return removed

    def _write_summary(
        self,
        *,
        supervisor,
        password,
        password_source,
        password_was_set,
        pin,
        pin_source,
        access_token,
    ):
        login_url = build_demo_absolute_url(reverse("accounts:login"))
        entry_url = build_demo_absolute_url(
            reverse("attendance:entry", args=[access_token.token])
        )
        qr_page_url = build_demo_absolute_url(
            reverse("attendance:token_qr", args=[access_token.pk])
        )
        qr_management_url = build_demo_absolute_url(
            reverse("admin:core_factoryaccesstoken_changelist")
        )
        self.stdout.write(self.style.SUCCESS("Demo dataset is ready."))
        self.stdout.write(f"Supervisor login: {login_url}")
        self.stdout.write(f"Supervisor username: {supervisor.username}")
        if password_was_set:
            self.stdout.write(
                f"Supervisor password: {password} ({password_source})"
            )
        else:
            self.stdout.write(
                "Supervisor password: unchanged "
                f"(configured source: {password_source})"
            )
        self.stdout.write(f"Employee entry: {entry_url}")
        self.stdout.write(f"Printable factory QR: {qr_page_url}")
        self.stdout.write(f"QR management: {qr_management_url}")
        self.stdout.write(f"Token UUID: {access_token.token}")
        self.stdout.write(
            "Demo employees: " + ", ".join(item[0] for item in EMPLOYEES)
        )
        self.stdout.write(f"Employee PIN: {pin} ({pin_source})")
        self.stdout.write("Created/reused counts:")
        for model_name, values in self.counts.items():
            self.stdout.write(
                f"  {model_name}: created={values['created']}, "
                f"reused={values['reused']}"
            )
        self.stdout.write(
            self.style.WARNING(
                "WARNING: These credentials and QR access are for a local demo only. "
                "The default password is unsafe for production."
            )
        )
