from datetime import time, timedelta

from django.core.exceptions import ValidationError
from django.db.models.deletion import ProtectedError
from django.test import TestCase
from django.utils import timezone

from .models import Department, FactoryAccessToken, FactorySite, Shift


class DepartmentModelTests(TestCase):
    def test_code_is_stripped_and_uppercased(self):
        department = Department(name="Production", code="  prod01  ")
        department.full_clean()

        self.assertEqual(department.code, "PROD01")

    def test_empty_name_is_rejected(self):
        department = Department(name="   ", code="PROD01")

        with self.assertRaises(ValidationError) as context:
            department.full_clean()

        self.assertIn("name", context.exception.message_dict)

    def test_normalized_duplicate_code_is_rejected(self):
        Department.objects.create(name="Production", code="PROD01")
        department = Department(name="Quality", code=" prod01 ")

        with self.assertRaises(ValidationError) as context:
            department.full_clean()

        self.assertIn("code", context.exception.message_dict)


class FactorySiteModelTests(TestCase):
    def test_code_is_stripped_and_uppercased(self):
        site = FactorySite(name="Main Factory", code="  fac01  ")
        site.full_clean()

        self.assertEqual(site.code, "FAC01")

    def test_empty_code_is_rejected(self):
        site = FactorySite(name="Main Factory", code="   ")

        with self.assertRaises(ValidationError) as context:
            site.full_clean()

        self.assertIn("code", context.exception.message_dict)

    def test_normalized_duplicate_code_is_rejected(self):
        FactorySite.objects.create(name="Main Factory", code="FAC01")
        site = FactorySite(name="Second Factory", code=" fac01 ")

        with self.assertRaises(ValidationError) as context:
            site.full_clean()

        self.assertIn("code", context.exception.message_dict)


class ShiftModelTests(TestCase):
    def test_day_shift_does_not_cross_midnight(self):
        shift = Shift(
            name="Day Shift",
            start_time=time(6),
            end_time=time(18),
        )
        shift.full_clean()

        self.assertFalse(shift.crosses_midnight)

    def test_night_shift_crosses_midnight(self):
        shift = Shift(
            name="Night Shift",
            start_time=time(18),
            end_time=time(6),
        )
        shift.full_clean()

        self.assertTrue(shift.crosses_midnight)

    def test_equal_start_and_end_times_cross_midnight(self):
        shift = Shift(
            name="Full-day Shift",
            start_time=time(0),
            end_time=time(0),
        )
        shift.full_clean()

        self.assertTrue(shift.crosses_midnight)

    def test_negative_grace_period_is_rejected(self):
        shift = Shift(
            name="Day Shift",
            start_time=time(6),
            end_time=time(18),
            grace_period_minutes=-1,
        )

        with self.assertRaises(ValidationError) as context:
            shift.full_clean()

        self.assertIn("grace_period_minutes", context.exception.message_dict)

    def test_grace_period_above_120_is_rejected(self):
        shift = Shift(
            name="Day Shift",
            start_time=time(6),
            end_time=time(18),
            grace_period_minutes=121,
        )

        with self.assertRaises(ValidationError) as context:
            shift.full_clean()

        self.assertIn("grace_period_minutes", context.exception.message_dict)


class FactoryAccessTokenModelTests(TestCase):
    def setUp(self):
        self.site = FactorySite.objects.create(name="Main Factory", code="FAC01")

    def make_token(self, **overrides):
        now = timezone.now()
        values = {
            "factory_site": self.site,
            "valid_from": now - timedelta(hours=1),
            "expires_at": now + timedelta(hours=1),
        }
        values.update(overrides)
        return FactoryAccessToken(**values)

    def test_expiry_equal_to_valid_from_is_rejected(self):
        boundary = timezone.now()
        token = self.make_token(valid_from=boundary, expires_at=boundary)

        with self.assertRaises(ValidationError) as context:
            token.full_clean()

        self.assertIn("expires_at", context.exception.message_dict)

    def test_expiry_before_valid_from_is_rejected(self):
        valid_from = timezone.now()
        token = self.make_token(
            valid_from=valid_from,
            expires_at=valid_from - timedelta(seconds=1),
        )

        with self.assertRaises(ValidationError) as context:
            token.full_clean()

        self.assertIn("expires_at", context.exception.message_dict)

    def test_active_token_in_valid_window_is_valid(self):
        self.assertTrue(self.make_token().is_valid)

    def test_future_token_is_not_valid(self):
        now = timezone.now()
        token = self.make_token(
            valid_from=now + timedelta(hours=1),
            expires_at=now + timedelta(hours=2),
        )

        self.assertFalse(token.is_valid)

    def test_expired_token_is_not_valid(self):
        now = timezone.now()
        token = self.make_token(
            valid_from=now - timedelta(hours=2),
            expires_at=now - timedelta(hours=1),
        )

        self.assertFalse(token.is_valid)

    def test_inactive_token_is_not_valid(self):
        self.assertFalse(self.make_token(is_active=False).is_valid)

    def test_token_for_inactive_site_is_not_valid(self):
        self.site.is_active = False

        self.assertFalse(self.make_token().is_valid)

    def test_referenced_factory_site_is_protected_from_deletion(self):
        token = self.make_token()
        token.full_clean()
        token.save()

        with self.assertRaises(ProtectedError):
            self.site.delete()
