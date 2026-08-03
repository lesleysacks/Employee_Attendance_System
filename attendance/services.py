from datetime import timedelta
from io import BytesIO

import qrcode
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from core.models import FactoryAccessToken
from employees.models import Employee


VERIFIED_SESSION_KEY = "attendance_verified_employee"
# Demo-only protection: a new browser session bypasses this counter, and attempts
# are not correlated across devices, identities, or networks. Production needs
# centralized, identity/network-aware rate limiting and monitoring.
ATTEMPT_SESSION_KEY = "attendance_verification_attempts"
VERIFICATION_LIFETIME = timedelta(minutes=5)
LOCKOUT_LIFETIME = timedelta(minutes=5)
MAX_FAILED_ATTEMPTS = 5

VERIFIED_SESSION_FIELDS = {
    "employee_id",
    "factory_access_token_id",
    "factory_site_id",
    "verified_at",
}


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
