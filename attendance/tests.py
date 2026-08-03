import os
import uuid
from datetime import date, time, timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core.models import Department, FactoryAccessToken, FactorySite, Shift
from employees.models import Employee

from .services import (
    ATTEMPT_SESSION_KEY,
    VERIFIED_SESSION_FIELDS,
    VERIFIED_SESSION_KEY,
)
from .views import ACCESS_ERROR_MESSAGE, INVALID_CREDENTIALS_MESSAGE, LOCKOUT_MESSAGE


FAST_TEST_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]


class AttendanceFixtureMixin:
    def setUp(self):
        super().setUp()
        self.now = timezone.now()
        self.department = Department.objects.create(name="Production", code="PROD")
        self.shift = Shift.objects.create(
            name="Day Shift",
            start_time=time(6),
            end_time=time(18),
        )
        self.site = FactorySite.objects.create(name="Main Factory", code="MAIN")
        self.access_token = FactoryAccessToken.objects.create(
            factory_site=self.site,
            valid_from=self.now - timedelta(hours=1),
            expires_at=self.now + timedelta(hours=1),
        )
        self.employee = self.create_employee()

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

    def entry_url(self, access_token=None):
        access_token = access_token or self.access_token
        return reverse("attendance:entry", args=[access_token.token])

    def verify_url(self, access_token=None):
        access_token = access_token or self.access_token
        return reverse("attendance:verify", args=[access_token.token])

    def verify_employee(self, employee_code="EMP001", pin="1234"):
        return self.client.post(
            self.verify_url(),
            {"employee_code": employee_code, "pin": pin},
        )


@override_settings(PASSWORD_HASHERS=FAST_TEST_HASHERS)
class FactoryEntryTokenTests(AttendanceFixtureMixin, TestCase):
    def assert_token_rejected(self, token_uuid):
        response = self.client.get(reverse("attendance:entry", args=[token_uuid]))
        self.assertEqual(response.status_code, 403)
        self.assertContains(
            response,
            ACCESS_ERROR_MESSAGE,
            status_code=403,
        )
        return response

    def test_valid_token_entry_page_returns_200(self):
        response = self.client.get(self.entry_url())

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.site.name)

    def test_unknown_token_returns_safe_error_response(self):
        response = self.assert_token_rejected(uuid.uuid4())

        self.assertNotContains(response, "unknown", status_code=403)

    def test_inactive_token_is_rejected(self):
        self.access_token.is_active = False
        self.access_token.save(update_fields=["is_active"])

        self.assert_token_rejected(self.access_token.token)

    def test_future_token_is_rejected(self):
        self.access_token.valid_from = self.now + timedelta(hours=1)
        self.access_token.expires_at = self.now + timedelta(hours=2)
        self.access_token.save(update_fields=["valid_from", "expires_at"])

        self.assert_token_rejected(self.access_token.token)

    def test_expired_token_is_rejected(self):
        self.access_token.valid_from = self.now - timedelta(hours=2)
        self.access_token.expires_at = self.now - timedelta(hours=1)
        self.access_token.save(update_fields=["valid_from", "expires_at"])

        self.assert_token_rejected(self.access_token.token)

    def test_token_for_inactive_site_is_rejected(self):
        self.site.is_active = False
        self.site.save(update_fields=["is_active"])

        self.assert_token_rejected(self.access_token.token)


@override_settings(PASSWORD_HASHERS=FAST_TEST_HASHERS)
class EmployeeVerificationTests(AttendanceFixtureMixin, TestCase):
    def test_valid_employee_code_and_pin_verify_successfully(self):
        response = self.verify_employee()

        self.assertRedirects(response, reverse("attendance:clocking"))
        self.assertIn(VERIFIED_SESSION_KEY, self.client.session)

    def test_employee_code_is_stripped_and_normalized(self):
        response = self.verify_employee(employee_code="  emp001  ")

        self.assertRedirects(response, reverse("attendance:clocking"))

    def test_incorrect_pin_returns_generic_error(self):
        response = self.verify_employee(pin="9999")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, INVALID_CREDENTIALS_MESSAGE)

    def test_unknown_employee_code_returns_same_generic_error(self):
        incorrect_pin_response = self.verify_employee(pin="9999")
        unknown_code_response = self.verify_employee(
            employee_code="UNKNOWN",
            pin="1234",
        )

        self.assertEqual(
            incorrect_pin_response.context["form"].non_field_errors(),
            unknown_code_response.context["form"].non_field_errors(),
        )
        self.assertContains(unknown_code_response, INVALID_CREDENTIALS_MESSAGE)

    def test_inactive_employee_is_rejected(self):
        Employee.objects.filter(pk=self.employee.pk).update(is_active=False)

        response = self.verify_employee()

        self.assertContains(response, INVALID_CREDENTIALS_MESSAGE)
        self.assertNotIn(VERIFIED_SESSION_KEY, self.client.session)

    def test_employee_with_inactive_django_user_is_rejected(self):
        get_user_model().objects.filter(pk=self.employee.user_id).update(is_active=False)

        response = self.verify_employee()

        self.assertContains(response, INVALID_CREDENTIALS_MESSAGE)
        self.assertNotIn(VERIFIED_SESSION_KEY, self.client.session)

    def test_employee_from_another_factory_site_is_rejected(self):
        other_site = FactorySite.objects.create(name="Second Factory", code="SECOND")
        Employee.objects.filter(pk=self.employee.pk).update(factory_site=other_site)

        response = self.verify_employee()

        self.assertContains(response, INVALID_CREDENTIALS_MESSAGE)
        self.assertNotIn(VERIFIED_SESSION_KEY, self.client.session)

    def test_success_stores_only_approved_verified_session_values(self):
        self.verify_employee()

        verified_data = self.client.session[VERIFIED_SESSION_KEY]
        self.assertEqual(set(verified_data), VERIFIED_SESSION_FIELDS)
        self.assertEqual(verified_data["employee_id"], self.employee.pk)
        self.assertEqual(
            verified_data["factory_access_token_id"],
            self.access_token.pk,
        )
        self.assertEqual(verified_data["factory_site_id"], self.site.pk)

    def test_successful_verification_rotates_session_key(self):
        session = self.client.session
        session["existing_session_value"] = True
        session.save()
        original_session_key = session.session_key

        self.verify_employee()

        self.assertNotEqual(self.client.session.session_key, original_session_key)

    def test_raw_pin_is_not_stored_in_session(self):
        self.verify_employee(pin="1234")

        self.assertNotIn("1234", str(dict(self.client.session)))

    def test_successful_verification_resets_failed_attempt_tracking(self):
        self.verify_employee(pin="9999")
        self.verify_employee(pin="9999")
        self.assertIn(ATTEMPT_SESSION_KEY, self.client.session)

        self.verify_employee(pin="1234")

        self.assertNotIn(ATTEMPT_SESSION_KEY, self.client.session)

    def test_employee_is_not_logged_in_through_django_authentication(self):
        response = self.verify_employee()

        self.assertFalse(response.wsgi_request.user.is_authenticated)
        self.assertNotIn("_auth_user_id", self.client.session)


@override_settings(PASSWORD_HASHERS=FAST_TEST_HASHERS)
class VerificationLockoutTests(AttendanceFixtureMixin, TestCase):
    def trigger_lockout(self):
        response = None
        for _ in range(5):
            response = self.verify_employee(pin="9999")
        return response

    def test_five_failed_attempts_trigger_lockout(self):
        response = self.trigger_lockout()

        state = self.client.session[ATTEMPT_SESSION_KEY][str(self.access_token.pk)]
        self.assertEqual(state["failed_attempts"], 5)
        self.assertIsNotNone(state["locked_until"])
        self.assertContains(response, LOCKOUT_MESSAGE)

    def test_lockout_blocks_further_attempts(self):
        self.trigger_lockout()

        response = self.verify_employee(pin="1234")

        self.assertContains(response, LOCKOUT_MESSAGE)
        self.assertNotIn(VERIFIED_SESSION_KEY, self.client.session)

    def test_lockout_expires_after_five_minutes(self):
        self.trigger_lockout()
        session = self.client.session
        attempts = session[ATTEMPT_SESSION_KEY]
        attempts[str(self.access_token.pk)]["locked_until"] = (
            timezone.now() - timedelta(seconds=1)
        ).isoformat()
        session[ATTEMPT_SESSION_KEY] = attempts
        session.save()

        response = self.verify_employee(pin="1234")

        self.assertRedirects(response, reverse("attendance:clocking"))
        self.assertNotIn(ATTEMPT_SESSION_KEY, self.client.session)


@override_settings(PASSWORD_HASHERS=FAST_TEST_HASHERS)
class VerifiedSessionTests(AttendanceFixtureMixin, TestCase):
    def set_verified_timestamp(self, verified_at):
        session = self.client.session
        verified_data = session[VERIFIED_SESSION_KEY]
        verified_data["verified_at"] = verified_at.isoformat()
        session[VERIFIED_SESSION_KEY] = verified_data
        session.save()

    def test_verified_session_expires_after_five_minutes(self):
        self.verify_employee()
        self.set_verified_timestamp(timezone.now() - timedelta(minutes=6))

        response = self.client.get(reverse("attendance:clocking"))

        self.assertRedirects(
            response,
            self.entry_url(),
            fetch_redirect_response=False,
        )
        self.assertNotIn(VERIFIED_SESSION_KEY, self.client.session)

    def test_invalid_verified_session_is_cleared(self):
        self.verify_employee()
        session = self.client.session
        verified_data = session[VERIFIED_SESSION_KEY]
        verified_data["employee_id"] = 999999
        session[VERIFIED_SESSION_KEY] = verified_data
        session.save()

        response = self.client.get(reverse("attendance:clocking"))

        self.assertRedirects(response, self.entry_url())
        self.assertNotIn(VERIFIED_SESSION_KEY, self.client.session)

    def test_clocking_panel_requires_verified_employee_session(self):
        response = self.client.get(reverse("attendance:clocking"))

        self.assertEqual(response.status_code, 403)
        self.assertContains(response, ACCESS_ERROR_MESSAGE, status_code=403)

    def test_clocking_panel_renders_for_valid_verified_session(self):
        self.verify_employee()

        response = self.client.get(reverse("attendance:clocking"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.employee.employee_code)
        self.assertContains(response, "Clock In")

    def test_token_invalidated_after_verification_clears_session(self):
        self.verify_employee()
        self.access_token.is_active = False
        self.access_token.save(update_fields=["is_active"])

        response = self.client.get(reverse("attendance:clocking"))

        self.assertRedirects(
            response,
            self.entry_url(),
            fetch_redirect_response=False,
        )
        self.assertNotIn(VERIFIED_SESSION_KEY, self.client.session)

    def test_clocking_panel_does_not_expose_pin_hash(self):
        self.verify_employee()

        response = self.client.get(reverse("attendance:clocking"))

        self.assertNotContains(response, self.employee.pin_hash)
        self.assertNotContains(response, "pin_hash")


@override_settings(PASSWORD_HASHERS=FAST_TEST_HASHERS)
class StaffQRTests(AttendanceFixtureMixin, TestCase):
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

    def qr_page_url(self):
        return reverse("attendance:token_qr", args=[self.access_token.pk])

    def qr_image_url(self):
        return reverse("attendance:token_qr_image", args=[self.access_token.pk])

    def test_anonymous_staff_qr_page_access_redirects_to_login(self):
        response = self.client.get(self.qr_page_url())

        self.assertRedirects(
            response,
            f"{reverse('accounts:login')}?next={self.qr_page_url()}",
        )

    def test_authenticated_non_staff_qr_page_access_returns_403(self):
        self.client.force_login(self.non_staff_user)

        response = self.client.get(self.qr_page_url())

        self.assertEqual(response.status_code, 403)

    def test_staff_qr_page_returns_200(self):
        self.client.force_login(self.staff_user)

        response = self.client.get(self.qr_page_url())

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.site.name)
        self.assertContains(response, self.entry_url())

    def test_qr_image_endpoint_returns_png_content(self):
        self.client.force_login(self.staff_user)

        response = self.client.get(self.qr_image_url())

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "image/png")
        self.assertTrue(response.content.startswith(b"\x89PNG\r\n\x1a\n"))

    def test_qr_response_contains_correct_entry_url(self):
        self.client.force_login(self.staff_user)
        expected_url = f"http://testserver{self.entry_url()}"

        response = self.client.get(self.qr_image_url())

        self.assertEqual(response["X-QR-Target"], expected_url)

        with patch.dict(
            os.environ,
            {"DEMO_BASE_URL": "http://192.168.1.102:8000/"},
        ):
            response = self.client.get(self.qr_image_url())

        self.assertEqual(
            response["X-QR-Target"],
            f"http://192.168.1.102:8000{self.entry_url()}",
        )

    def test_qr_page_warns_when_token_is_not_currently_valid(self):
        self.access_token.is_active = False
        self.access_token.save(update_fields=["is_active"])
        self.client.force_login(self.staff_user)

        response = self.client.get(self.qr_page_url())

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "This token is not currently valid")
