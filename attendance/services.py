from datetime import datetime, timedelta
from io import BytesIO

import qrcode
from django.db import IntegrityError, transaction
from django.db.models import Sum
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from core.models import FactoryAccessToken
from employees.models import Employee

from .models import AttendanceEvent, AttendanceSession, BreakPeriod


VERIFIED_SESSION_KEY = "attendance_verified_employee"
# Demo-only protection: a new browser session bypasses this counter, and attempts
# are not correlated across devices, identities, or networks. Production needs
# centralized, identity/network-aware rate limiting and monitoring.
ATTEMPT_SESSION_KEY = "attendance_verification_attempts"
VERIFICATION_LIFETIME = timedelta(minutes=5)
LOCKOUT_LIFETIME = timedelta(minutes=5)
MAX_FAILED_ATTEMPTS = 5
CLOCK_OUT_SUMMARY_KEY = "attendance_clock_out_summary"
CLOCK_OUT_SUMMARY_LIFETIME = timedelta(minutes=5)

CLOCK_IN_ACTION = "clock-in"
BREAK_START_ACTION = "break-start"
BREAK_END_ACTION = "break-end"
CLOCK_OUT_ACTION = "clock-out"

VERIFIED_SESSION_FIELDS = {
    "employee_id",
    "factory_access_token_id",
    "factory_site_id",
    "verified_at",
}


class AttendanceActionError(Exception):
    """A safe, user-facing attendance transition error."""


def token_is_valid(access_token, at=None):
    at = at or timezone.now()
    return (
        access_token.is_active
        and access_token.factory_site.is_active
        and at >= access_token.valid_from
        and at < access_token.expires_at
    )


def get_valid_access_token(token_uuid, at=None):
    try:
        access_token = FactoryAccessToken.objects.select_related(
            "factory_site"
        ).get(token=token_uuid)
    except FactoryAccessToken.DoesNotExist:
        return None

    return access_token if token_is_valid(access_token, at=at) else None


def verify_employee_credentials(employee_code, raw_pin, access_token):
    normalized_code = employee_code.strip().upper()
    try:
        employee = Employee.objects.select_related("user").get(
            employee_code=normalized_code
        )
    except Employee.DoesNotExist:
        return None

    pin_is_valid = employee.check_pin(raw_pin)
    if (
        not pin_is_valid
        or not employee.is_active
        or not employee.user.is_active
        or employee.factory_site_id != access_token.factory_site_id
    ):
        return None
    return employee


def _parse_aware_datetime(value):
    if not isinstance(value, str):
        return None
    parsed_value = parse_datetime(value)
    if parsed_value is None or timezone.is_naive(parsed_value):
        return None
    return parsed_value


def _attempts_for_session(session):
    attempts = session.get(ATTEMPT_SESSION_KEY, {})
    return attempts if isinstance(attempts, dict) else {}


def verification_is_locked(session, access_token_id, at=None):
    at = at or timezone.now()
    attempts = _attempts_for_session(session)
    token_key = str(access_token_id)
    state = attempts.get(token_key)
    if not isinstance(state, dict):
        return False

    locked_until = _parse_aware_datetime(state.get("locked_until"))
    if locked_until and at < locked_until:
        return True

    if locked_until:
        attempts.pop(token_key, None)
        if attempts:
            session[ATTEMPT_SESSION_KEY] = attempts
        else:
            session.pop(ATTEMPT_SESSION_KEY, None)
    return False


def record_failed_verification(session, access_token_id, at=None):
    at = at or timezone.now()
    if verification_is_locked(session, access_token_id, at=at):
        return True

    attempts = _attempts_for_session(session)
    token_key = str(access_token_id)
    state = attempts.get(token_key, {})
    failed_attempts = int(state.get("failed_attempts", 0)) + 1
    state = {"failed_attempts": failed_attempts, "locked_until": None}

    if failed_attempts >= MAX_FAILED_ATTEMPTS:
        state["locked_until"] = (at + LOCKOUT_LIFETIME).isoformat()

    attempts[token_key] = state
    session[ATTEMPT_SESSION_KEY] = attempts
    return state["locked_until"] is not None


def clear_failed_verifications(session, access_token_id):
    attempts = _attempts_for_session(session)
    attempts.pop(str(access_token_id), None)
    if attempts:
        session[ATTEMPT_SESSION_KEY] = attempts
    else:
        session.pop(ATTEMPT_SESSION_KEY, None)


def store_verified_employee_session(session, employee, access_token, at=None):
    at = at or timezone.now()
    session[VERIFIED_SESSION_KEY] = {
        "employee_id": employee.pk,
        "factory_access_token_id": access_token.pk,
        "factory_site_id": access_token.factory_site_id,
        "verified_at": at.isoformat(),
    }


def clear_verified_employee_session(session):
    session.pop(VERIFIED_SESSION_KEY, None)


def validate_verified_employee_session(session, at=None):
    at = at or timezone.now()
    data = session.get(VERIFIED_SESSION_KEY)
    access_token = None

    if not isinstance(data, dict) or set(data) != VERIFIED_SESSION_FIELDS:
        clear_verified_employee_session(session)
        return None, None

    try:
        employee_id = int(data["employee_id"])
        access_token_id = int(data["factory_access_token_id"])
        factory_site_id = int(data["factory_site_id"])
    except (TypeError, ValueError):
        clear_verified_employee_session(session)
        return None, None

    try:
        access_token = FactoryAccessToken.objects.select_related(
            "factory_site"
        ).get(pk=access_token_id)
    except FactoryAccessToken.DoesNotExist:
        clear_verified_employee_session(session)
        return None, None

    verified_at = _parse_aware_datetime(data["verified_at"])
    if (
        verified_at is None
        or verified_at > at
        or at - verified_at >= VERIFICATION_LIFETIME
    ):
        clear_verified_employee_session(session)
        return None, access_token

    try:
        employee = Employee.objects.select_related(
            "user",
            "department",
            "shift",
            "factory_site",
        ).get(pk=employee_id)
    except Employee.DoesNotExist:
        clear_verified_employee_session(session)
        return None, access_token

    if (
        not employee.is_active
        or not employee.user.is_active
        or not token_is_valid(access_token, at=at)
        or access_token.factory_site_id != factory_site_id
        or employee.factory_site_id != access_token.factory_site_id
    ):
        clear_verified_employee_session(session)
        return None, access_token

    return employee, access_token


def _action_timestamp(timestamp=None):
    timestamp = timestamp or timezone.now()
    if timezone.is_naive(timestamp):
        raise ValueError("Attendance timestamps must be timezone-aware.")
    return timestamp


def determine_work_date(timestamp, shift):
    local_timestamp = timezone.localtime(timestamp)
    local_time = local_timestamp.time().replace(tzinfo=None)
    if shift.crosses_midnight and local_time <= shift.end_time:
        return local_timestamp.date() - timedelta(days=1)
    return local_timestamp.date()


def calculate_lateness(clock_in_at, work_date, shift):
    scheduled_start = timezone.make_aware(
        datetime.combine(work_date, shift.start_time),
        timezone.get_current_timezone(),
    )
    grace_deadline = scheduled_start + timedelta(
        minutes=shift.grace_period_minutes
    )
    if clock_in_at <= grace_deadline:
        return False, 0

    late_minutes = int((clock_in_at - grace_deadline).total_seconds() // 60)
    return True, max(0, late_minutes)


def calculate_break_minutes(attendance_session):
    total = attendance_session.break_periods.filter(is_complete=True).aggregate(
        total=Sum("duration_minutes")
    )["total"]
    return total or 0


def calculate_work_minutes(clock_in_at, clock_out_at, total_break_minutes):
    elapsed_minutes = int((clock_out_at - clock_in_at).total_seconds() // 60)
    return max(0, elapsed_minutes - total_break_minutes)


def get_available_actions(attendance_session):
    if attendance_session is None:
        return [CLOCK_IN_ACTION]
    if attendance_session.is_complete:
        return []
    if attendance_session.status == AttendanceSession.Status.WORKING:
        return [BREAK_START_ACTION, CLOCK_OUT_ACTION]
    if attendance_session.status == AttendanceSession.Status.ON_BREAK:
        return [BREAK_END_ACTION]
    return []


def get_active_attendance_session(employee, for_update=False):
    queryset = AttendanceSession.objects.select_related(
        "employee",
        "employee__user",
        "shift",
        "factory_site",
    ).filter(employee=employee, is_complete=False)
    if for_update:
        queryset = queryset.select_for_update()
    return queryset.first()


def get_clocking_panel_session(employee, at=None):
    active_session = get_active_attendance_session(employee)
    if active_session is not None:
        return active_session

    at = at or timezone.now()
    current_work_date = determine_work_date(at, employee.shift)
    return AttendanceSession.objects.select_related(
        "shift",
        "factory_site",
    ).filter(
        employee=employee,
        work_date=current_work_date,
        is_complete=True,
    ).first()


def _lock_action_context(employee, access_token, timestamp):
    try:
        locked_employee = Employee.objects.select_for_update().select_related(
            "user",
            "shift",
            "factory_site",
            "department",
        ).get(pk=employee.pk)
        locked_token = FactoryAccessToken.objects.select_for_update().select_related(
            "factory_site"
        ).get(pk=access_token.pk)
    except (Employee.DoesNotExist, FactoryAccessToken.DoesNotExist) as exc:
        raise AttendanceActionError(
            "Attendance access is no longer valid. Please scan the QR code again."
        ) from exc

    if not locked_employee.is_active or not locked_employee.user.is_active:
        raise AttendanceActionError("This employee account is not active.")
    if not token_is_valid(locked_token, at=timestamp):
        raise AttendanceActionError(
            "Attendance access is no longer valid. Please scan the QR code again."
        )
    if locked_employee.factory_site_id != locked_token.factory_site_id:
        raise AttendanceActionError(
            "This employee is not assigned to the selected factory site."
        )
    return locked_employee, locked_token


def _create_event(
    attendance_session,
    employee,
    access_token,
    action,
    timestamp,
    ip_address=None,
    user_agent="",
):
    return AttendanceEvent.objects.create(
        attendance_session=attendance_session,
        employee=employee,
        action=action,
        timestamp=timestamp,
        factory_site=attendance_session.factory_site,
        access_token=access_token,
        ip_address=ip_address or None,
        user_agent=user_agent or "",
    )


@transaction.atomic
def clock_in(
    employee,
    access_token,
    *,
    timestamp=None,
    ip_address=None,
    user_agent="",
):
    timestamp = _action_timestamp(timestamp)
    employee, access_token = _lock_action_context(
        employee,
        access_token,
        timestamp,
    )
    if get_active_attendance_session(employee, for_update=True) is not None:
        raise AttendanceActionError(
            "You already have an unfinished attendance session."
        )

    work_date = determine_work_date(timestamp, employee.shift)
    is_late, late_minutes = calculate_lateness(
        timestamp,
        work_date,
        employee.shift,
    )
    try:
        attendance_session = AttendanceSession.objects.create(
            employee=employee,
            shift=employee.shift,
            factory_site=employee.factory_site,
            work_date=work_date,
            clock_in_time=timestamp,
            status=AttendanceSession.Status.WORKING,
            is_late=is_late,
            late_minutes=late_minutes,
        )
    except IntegrityError as exc:
        raise AttendanceActionError(
            "You already have an unfinished attendance session."
        ) from exc

    _create_event(
        attendance_session,
        employee,
        access_token,
        AttendanceEvent.Action.CLOCK_IN,
        timestamp,
        ip_address,
        user_agent,
    )
    return attendance_session


def _locked_active_session(employee, required_action):
    attendance_session = get_active_attendance_session(employee, for_update=True)
    if attendance_session is None:
        raise AttendanceActionError("Clock in before using this attendance action.")
    if attendance_session.factory_site_id != employee.factory_site_id:
        raise AttendanceActionError(
            "The active attendance session belongs to another factory site."
        )
    if required_action not in get_available_actions(attendance_session):
        raise AttendanceActionError("That attendance action is not available now.")
    return attendance_session


@transaction.atomic
def start_break(
    employee,
    access_token,
    *,
    timestamp=None,
    ip_address=None,
    user_agent="",
):
    timestamp = _action_timestamp(timestamp)
    employee, access_token = _lock_action_context(
        employee,
        access_token,
        timestamp,
    )
    attendance_session = _locked_active_session(employee, BREAK_START_ACTION)
    try:
        BreakPeriod.objects.create(
            attendance_session=attendance_session,
            start_time=timestamp,
        )
    except IntegrityError as exc:
        raise AttendanceActionError("A break is already in progress.") from exc

    attendance_session.status = AttendanceSession.Status.ON_BREAK
    attendance_session.save(update_fields=["status", "updated_at"])
    _create_event(
        attendance_session,
        employee,
        access_token,
        AttendanceEvent.Action.BREAK_START,
        timestamp,
        ip_address,
        user_agent,
    )
    return attendance_session


@transaction.atomic
def end_break(
    employee,
    access_token,
    *,
    timestamp=None,
    ip_address=None,
    user_agent="",
):
    timestamp = _action_timestamp(timestamp)
    employee, access_token = _lock_action_context(
        employee,
        access_token,
        timestamp,
    )
    attendance_session = _locked_active_session(employee, BREAK_END_ACTION)
    break_period = attendance_session.break_periods.select_for_update().filter(
        is_complete=False
    ).first()
    if break_period is None:
        raise AttendanceActionError("No break is currently in progress.")
    if timestamp <= break_period.start_time:
        raise AttendanceActionError("Break end time must be later than its start.")

    break_period.end_time = timestamp
    break_period.duration_minutes = int(
        (timestamp - break_period.start_time).total_seconds() // 60
    )
    break_period.is_complete = True
    break_period.save(
        update_fields=[
            "end_time",
            "duration_minutes",
            "is_complete",
            "updated_at",
        ]
    )

    attendance_session.status = AttendanceSession.Status.WORKING
    attendance_session.total_break_minutes = calculate_break_minutes(
        attendance_session
    )
    attendance_session.save(
        update_fields=["status", "total_break_minutes", "updated_at"]
    )
    _create_event(
        attendance_session,
        employee,
        access_token,
        AttendanceEvent.Action.BREAK_END,
        timestamp,
        ip_address,
        user_agent,
    )
    return attendance_session


@transaction.atomic
def clock_out(
    employee,
    access_token,
    *,
    timestamp=None,
    ip_address=None,
    user_agent="",
):
    timestamp = _action_timestamp(timestamp)
    employee, access_token = _lock_action_context(
        employee,
        access_token,
        timestamp,
    )
    attendance_session = _locked_active_session(employee, CLOCK_OUT_ACTION)
    total_break_minutes = calculate_break_minutes(attendance_session)
    total_work_minutes = calculate_work_minutes(
        attendance_session.clock_in_time,
        timestamp,
        total_break_minutes,
    )

    attendance_session.clock_out_time = timestamp
    attendance_session.status = AttendanceSession.Status.COMPLETED
    attendance_session.total_break_minutes = total_break_minutes
    attendance_session.total_work_minutes = total_work_minutes
    attendance_session.is_complete = True
    attendance_session.save(
        update_fields=[
            "clock_out_time",
            "status",
            "total_break_minutes",
            "total_work_minutes",
            "is_complete",
            "updated_at",
        ]
    )
    _create_event(
        attendance_session,
        employee,
        access_token,
        AttendanceEvent.Action.CLOCK_OUT,
        timestamp,
        ip_address,
        user_agent,
    )
    return attendance_session


ACTION_HANDLERS = {
    CLOCK_IN_ACTION: clock_in,
    BREAK_START_ACTION: start_break,
    BREAK_END_ACTION: end_break,
    CLOCK_OUT_ACTION: clock_out,
}


def perform_attendance_action(
    action,
    employee,
    access_token,
    *,
    timestamp=None,
    ip_address=None,
    user_agent="",
):
    handler = ACTION_HANDLERS.get(action)
    if handler is None:
        raise AttendanceActionError("Unknown attendance action.")
    return handler(
        employee,
        access_token,
        timestamp=timestamp,
        ip_address=ip_address,
        user_agent=user_agent,
    )


def store_clock_out_summary(session, attendance_session, at=None):
    at = at or timezone.now()
    session[CLOCK_OUT_SUMMARY_KEY] = {
        "employee_name": attendance_session.employee.user.get_full_name(),
        "clock_in_time": attendance_session.clock_in_time.isoformat(),
        "clock_out_time": attendance_session.clock_out_time.isoformat(),
        "total_break_minutes": attendance_session.total_break_minutes,
        "total_work_minutes": attendance_session.total_work_minutes,
        "is_late": attendance_session.is_late,
        "late_minutes": attendance_session.late_minutes,
        "stored_at": at.isoformat(),
    }


def consume_clock_out_summary(session, at=None):
    at = at or timezone.now()
    summary = session.pop(CLOCK_OUT_SUMMARY_KEY, None)
    if not isinstance(summary, dict):
        return None
    stored_at = _parse_aware_datetime(summary.get("stored_at"))
    if (
        stored_at is None
        or stored_at > at
        or at - stored_at >= CLOCK_OUT_SUMMARY_LIFETIME
    ):
        return None
    clock_in_time = _parse_aware_datetime(summary.get("clock_in_time"))
    clock_out_time = _parse_aware_datetime(summary.get("clock_out_time"))
    if clock_in_time is None or clock_out_time is None:
        return None
    summary["clock_in_time"] = clock_in_time
    summary["clock_out_time"] = clock_out_time
    summary.pop("stored_at", None)
    return summary


def generate_qr_png(target_url):
    qr_code = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=10,
        border=4,
    )
    qr_code.add_data(target_url)
    qr_code.make(fit=True)
    image = qr_code.make_image(fill_color="black", back_color="white")
    output = BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()
