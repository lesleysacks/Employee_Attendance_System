from dataclasses import dataclass
from datetime import date

from django.db.models import Q
from django.utils import timezone

from attendance.models import AttendanceSession
from employees.models import Employee


@dataclass(frozen=True)
class DashboardFilters:
    selected_date: date
    factory_site_id: int | None = None
    department_id: int | None = None
    shift_id: int | None = None
    status: str = ""
    late_status: str = ""
    search: str = ""


@dataclass(frozen=True)
class RegisterRow:
    employee: Employee
    session: AttendanceSession | None
    duplicate_sessions: tuple[AttendanceSession, ...]
    record_health: str

    @property
    def duplicate_count(self):
        return len(self.duplicate_sessions)

    @property
    def needs_review(self):
        return self.duplicate_count > 1


@dataclass(frozen=True)
class DashboardSummary:
    total_active_employees: int
    clocked_in: int
    working: int
    on_break: int
    completed: int
    late: int
    incomplete: int
    not_clocked_in: int


@dataclass(frozen=True)
class DashboardData:
    rows: tuple[RegisterRow, ...]
    all_rows: tuple[RegisterRow, ...]
    summary: DashboardSummary


def active_employees(filters):
    queryset = Employee.objects.filter(
        is_active=True,
        user__is_active=True,
        department__is_active=True,
        shift__is_active=True,
        factory_site__is_active=True,
    ).select_related("user", "department", "shift", "factory_site")

    for field, value in (
        ("factory_site_id", filters.factory_site_id),
        ("department_id", filters.department_id),
        ("shift_id", filters.shift_id),
    ):
        if value:
            queryset = queryset.filter(**{field: value})

    if filters.search:
        queryset = queryset.filter(
            Q(employee_code__icontains=filters.search)
            | Q(user__first_name__icontains=filters.search)
            | Q(user__last_name__icontains=filters.search)
        )
    return queryset


def session_is_incomplete(session, today=None):
    if not session:
        return False
    today = today or timezone.localdate()
    return session.status == AttendanceSession.Status.INCOMPLETE or (
        session.work_date < today
        and (
            not session.is_complete
            or (session.clock_in_time is not None and session.clock_out_time is None)
        )
    )


def record_health(session, duplicate_count, today=None):
    if duplicate_count > 1:
        return "Needs review"
    if session_is_incomplete(session, today):
        return "Incomplete"
    if session and session.status == AttendanceSession.Status.ON_BREAK:
        return "On break"
    if session and session.is_late:
        return "Late"
    if not session:
        return "Not clocked in"
    return "Good"


def _row_sort_key(row):
    # Operational exceptions come first, then the latest clock-in, then name/code.
    health_priority = {
        "Needs review": 0,
        "Incomplete": 1,
        "On break": 2,
        "Late": 3,
        "Not clocked in": 4,
        "Good": 5,
    }
    clock_in = row.session.clock_in_time if row.session else None
    clock_in_priority = -clock_in.timestamp() if clock_in else 0
    user = row.employee.user
    return (
        health_priority[row.record_health],
        clock_in_priority,
        user.last_name.casefold(),
        user.first_name.casefold(),
        row.employee.employee_code.casefold(),
    )


def _matches_session_filters(row, filters):
    if filters.status and (
        row.session is None or row.session.status != filters.status
    ):
        return False
    if filters.late_status == "late":
        return bool(row.session and row.session.is_late)
    if filters.late_status == "on_time":
        return bool(row.session and not row.session.is_late)
    return True


def get_dashboard_summary(rows, today=None):
    today = today or timezone.localdate()
    clocked_statuses = {
        AttendanceSession.Status.WORKING,
        AttendanceSession.Status.ON_BREAK,
        AttendanceSession.Status.COMPLETED,
        AttendanceSession.Status.INCOMPLETE,
    }
    sessions = [row.session for row in rows if row.session]
    return DashboardSummary(
        total_active_employees=len(rows),
        clocked_in=sum(session.status in clocked_statuses for session in sessions),
        working=sum(
            session.status == AttendanceSession.Status.WORKING for session in sessions
        ),
        on_break=sum(
            session.status == AttendanceSession.Status.ON_BREAK for session in sessions
        ),
        completed=sum(
            session.status == AttendanceSession.Status.COMPLETED and session.is_complete
            for session in sessions
        ),
        late=sum(session.is_late for session in sessions),
        incomplete=sum(session_is_incomplete(session, today) for session in sessions),
        not_clocked_in=sum(row.session is None for row in rows),
    )


def get_dashboard_data(filters):
    employees = list(active_employees(filters))
    sessions_by_employee = {}
    if employees:
        sessions = AttendanceSession.objects.filter(
            employee_id__in=[employee.pk for employee in employees],
            work_date=filters.selected_date,
        ).select_related(
            "employee__user",
            "employee__department",
            "employee__shift",
            "employee__factory_site",
            "shift",
            "factory_site",
        ).order_by("employee_id", "-clock_in_time", "-created_at")
        for session in sessions:
            sessions_by_employee.setdefault(session.employee_id, []).append(session)

    today = timezone.localdate()
    all_rows = []
    for employee in employees:
        employee_sessions = tuple(sessions_by_employee.get(employee.pk, ()))
        session = employee_sessions[0] if employee_sessions else None
        all_rows.append(
            RegisterRow(
                employee=employee,
                session=session,
                duplicate_sessions=employee_sessions,
                record_health=record_health(session, len(employee_sessions), today),
            )
        )

    all_rows.sort(key=_row_sort_key)
    filtered_rows = tuple(
        row for row in all_rows if _matches_session_filters(row, filters)
    )
    return DashboardData(
        rows=filtered_rows,
        all_rows=tuple(all_rows),
        summary=get_dashboard_summary(all_rows, today),
    )


def get_not_clocked_in_employees(filters):
    return tuple(
        row.employee for row in get_dashboard_data(filters).all_rows if not row.session
    )


def get_daily_register(filters):
    return get_dashboard_data(filters).rows


def get_filtered_sessions(filters):
    return tuple(row.session for row in get_dashboard_data(filters).rows if row.session)


def get_duplicate_session_counts(filters):
    return {
        row.employee.pk: row.duplicate_count
        for row in get_dashboard_data(filters).all_rows
        if row.duplicate_count > 1
    }
