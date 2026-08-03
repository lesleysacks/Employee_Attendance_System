import tempfile
from datetime import date, time
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError
from django.test import TestCase, override_settings
from django.urls import reverse

from core.models import Department, FactorySite, Shift

from .forms import EmployeeCreateForm
from .models import Employee


class EmployeeFixtureMixin:
    def setUp(self):
        super().setUp()
        self.department = Department.objects.create(name="Production", code="PROD")
        self.shift = Shift.objects.create(
            name="Day Shift",
            start_time=time(6),
            end_time=time(18),
        )
        self.site = FactorySite.objects.create(name="Main Factory", code="MAIN")

    def employee_form_data(self, **overrides):
        data = {
            "first_name": "Alice",
            "last_name": "Worker",
            "employee_code": "EMP001",
            "department": str(self.department.pk),
            "shift": str(self.shift.pk),
            "factory_site": str(self.site.pk),
            "phone_number": "0123456789",
            "employment_start_date": "2026-08-01",
            "temporary_pin": "0042",
            "confirm_temporary_pin": "0042",
            "is_active": "on",
        }
        data.update(overrides)
        return data

    def create_employee(
        self,
        *,
        employee_code="EMP001",
        username="employee_emp001",
        first_name="Alice",
        last_name="Worker",
        is_active=True,
        department=None,
        shift=None,
        site=None,
    ):
        user = get_user_model().objects.create_user(
            username=username,
            first_name=first_name,
            last_name=last_name,
        )
        employee = Employee(
            user=user,
            employee_code=employee_code,
            department=department or self.department,
            shift=shift or self.shift,
            factory_site=site or self.site,
            is_active=is_active,
            employment_start_date=date(2026, 8, 1),
        )
        employee.set_pin("1234")
        employee.save()
        return employee


class EmployeeModelTests(EmployeeFixtureMixin, TestCase):
    def test_employee_code_is_stripped_and_uppercased(self):
        user = get_user_model().objects.create_user(username="employee_one")
        employee = Employee(
            user=user,
            employee_code="  emp001  ",
            department=self.department,
            shift=self.shift,
            factory_site=self.site,
            pin_hash="hash",
            employment_start_date=date(2026, 8, 1),
        )
        employee.full_clean()

        self.assertEqual(employee.employee_code, "EMP001")

    def test_empty_employee_code_is_rejected(self):
        user = get_user_model().objects.create_user(username="employee_one")
        employee = Employee(
            user=user,
            employee_code="   ",
            department=self.department,
            shift=self.shift,
            factory_site=self.site,
            pin_hash="hash",
            employment_start_date=date(2026, 8, 1),
        )

        with self.assertRaises(ValidationError) as context:
            employee.full_clean()

        self.assertIn("employee_code", context.exception.message_dict)

    def test_normalized_duplicate_employee_code_is_rejected(self):
        self.create_employee()
        user = get_user_model().objects.create_user(username="employee_two")
        employee = Employee(
            user=user,
            employee_code=" emp001 ",
            department=self.department,
            shift=self.shift,
            factory_site=self.site,
            pin_hash="hash",
            employment_start_date=date(2026, 8, 1),
        )

        with self.assertRaises(ValidationError) as context:
            employee.full_clean()

        self.assertIn("employee_code", context.exception.message_dict)

    def test_pin_is_hashed_instead_of_stored_as_raw_text(self):
        employee = self.create_employee()

        self.assertNotEqual(employee.pin_hash, "1234")
        self.assertNotIn("1234", employee.pin_hash)

    def test_correct_pin_passes_check(self):
        employee = self.create_employee()

        self.assertTrue(employee.check_pin("1234"))

    def test_incorrect_pin_fails_check(self):
        employee = self.create_employee()

        self.assertFalse(employee.check_pin("9999"))

    def test_inactive_employee_deactivates_linked_user(self):
        employee = self.create_employee(is_active=False)

        self.assertFalse(employee.user.is_active)

    def test_reactivating_employee_reactivates_linked_user(self):
        employee = self.create_employee(is_active=False)
        employee.is_active = True
        employee.save(update_fields=["is_active", "updated_at"])

        self.assertTrue(employee.user.is_active)


class EmployeeCreateFormTests(EmployeeFixtureMixin, TestCase):
    def test_invalid_pin_lengths_are_rejected(self):
        for pin in ("123", "12345"):
            with self.subTest(pin=pin):
                form = EmployeeCreateForm(
                    data=self.employee_form_data(
                        temporary_pin=pin,
                        confirm_temporary_pin=pin,
                    )
                )
                self.assertFalse(form.is_valid())
                self.assertIn("temporary_pin", form.errors)

    def test_non_numeric_pin_is_rejected(self):
        form = EmployeeCreateForm(
            data=self.employee_form_data(
                temporary_pin="ab12",
                confirm_temporary_pin="ab12",
            )
        )

        self.assertFalse(form.is_valid())
        self.assertIn("temporary_pin", form.errors)

    def test_mismatched_pin_confirmation_is_rejected(self):
        form = EmployeeCreateForm(
            data=self.employee_form_data(confirm_temporary_pin="0043")
        )

        self.assertFalse(form.is_valid())
        self.assertIn("confirm_temporary_pin", form.errors)

    def test_inactive_core_choices_are_rejected(self):
        inactive_department = Department.objects.create(
            name="Closed Department",
            code="CLOSED",
            is_active=False,
        )
        form = EmployeeCreateForm(
            data=self.employee_form_data(department=str(inactive_department.pk))
        )

        self.assertFalse(form.is_valid())
        self.assertIn("department", form.errors)

    def test_creation_creates_user_and_employee(self):
        form = EmployeeCreateForm(data=self.employee_form_data())
        self.assertTrue(form.is_valid(), form.errors)

        employee = form.save()

        self.assertEqual(Employee.objects.count(), 1)
        self.assertEqual(get_user_model().objects.count(), 1)
        self.assertEqual(employee.user.username, "employee_emp001")

    def test_created_user_has_unusable_password(self):
        form = EmployeeCreateForm(data=self.employee_form_data())
        self.assertTrue(form.is_valid(), form.errors)

        employee = form.save()

        self.assertFalse(employee.user.has_usable_password())

    def test_creation_stores_first_and_last_names(self):
        form = EmployeeCreateForm(
            data=self.employee_form_data(first_name=" Nomsa ", last_name=" Dlamini ")
        )
        self.assertTrue(form.is_valid(), form.errors)

        employee = form.save()

        self.assertEqual(employee.user.first_name, "Nomsa")
        self.assertEqual(employee.user.last_name, "Dlamini")

    def test_creation_is_atomic_when_employee_save_fails(self):
        form = EmployeeCreateForm(data=self.employee_form_data())
        self.assertTrue(form.is_valid(), form.errors)

        with patch("employees.forms.Employee.save", side_effect=IntegrityError("forced")):
            with self.assertRaises(IntegrityError):
                form.save()

        self.assertEqual(Employee.objects.count(), 0)
        self.assertEqual(get_user_model().objects.count(), 0)

    def test_inactive_employee_is_created_with_inactive_user(self):
        data = self.employee_form_data()
        data.pop("is_active")
        form = EmployeeCreateForm(data=data)
        self.assertTrue(form.is_valid(), form.errors)

        employee = form.save()

        self.assertFalse(employee.is_active)
        self.assertFalse(employee.user.is_active)

    def test_generated_username_ignores_spaces_and_mixed_case(self):
        form = EmployeeCreateForm(
            data=self.employee_form_data(employee_code=" EmP 001 ")
        )
        self.assertTrue(form.is_valid(), form.errors)

        employee = form.save()

        self.assertEqual(employee.user.username, "employee_emp001")
        self.assertEqual(employee.employee_code, "EMP 001")


class EmployeePhotoTests(EmployeeFixtureMixin, TestCase):
    def setUp(self):
        self.temporary_media = tempfile.TemporaryDirectory()
        self.media_override = override_settings(MEDIA_ROOT=self.temporary_media.name)
        self.media_override.enable()
        super().setUp()

    def tearDown(self):
        self.media_override.disable()
        self.temporary_media.cleanup()
        super().tearDown()

    def test_creation_stores_photo_in_temporary_media(self):
        photo = SimpleUploadedFile(
            "employee.gif",
            (
                b"GIF87a\x01\x00\x01\x00\x80\x01\x00\x00\x00\x00ccc,"
                b"\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;"
            ),
            content_type="image/gif",
        )
        form = EmployeeCreateForm(
            data=self.employee_form_data(),
            files={"photo": photo},
        )
        self.assertTrue(form.is_valid(), form.errors)

        employee = form.save()

        self.assertTrue(employee.photo.name.startswith("employee_photos/"))
        self.assertTrue(Path(employee.photo.path).exists())


class EmployeeViewTests(EmployeeFixtureMixin, TestCase):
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
            is_staff=False,
        )
        self.employee = self.create_employee()

    def test_anonymous_employee_list_access_redirects_to_login(self):
        response = self.client.get(reverse("employees:list"))

        self.assertRedirects(
            response,
            f"{reverse('accounts:login')}?next={reverse('employees:list')}",
        )

    def test_authenticated_non_staff_employee_list_access_returns_403(self):
        self.client.force_login(self.non_staff_user)

        response = self.client.get(reverse("employees:list"))

        self.assertEqual(response.status_code, 403)

    def test_staff_employee_list_access_returns_200(self):
        self.client.force_login(self.staff_user)

        response = self.client.get(reverse("employees:list"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.employee.employee_code)

    def test_employee_list_searches_code_and_name(self):
        other = self.create_employee(
            employee_code="EMP002",
            username="employee_emp002",
            first_name="Bongani",
            last_name="Mokoena",
        )
        self.client.force_login(self.staff_user)

        for query in ("EMP002", "Bongani", "Mokoena"):
            with self.subTest(query=query):
                response = self.client.get(reverse("employees:list"), {"q": query})
                self.assertContains(response, other.employee_code)
                self.assertNotContains(response, self.employee.employee_code)

    def test_employee_list_filters_by_core_records_and_status(self):
        other_department = Department.objects.create(name="Quality", code="QA")
        other_shift = Shift.objects.create(
            name="Night Shift",
            start_time=time(18),
            end_time=time(6),
        )
        other_site = FactorySite.objects.create(name="Second Factory", code="SECOND")
        other = self.create_employee(
            employee_code="EMP002",
            username="employee_emp002",
            department=other_department,
            shift=other_shift,
            site=other_site,
            is_active=False,
        )
        self.client.force_login(self.staff_user)

        filters = (
            {"department": other_department.pk},
            {"shift": other_shift.pk},
            {"factory_site": other_site.pk},
            {"is_active": "0"},
        )
        for query_parameters in filters:
            with self.subTest(filters=query_parameters):
                response = self.client.get(
                    reverse("employees:list"),
                    query_parameters,
                )
                self.assertContains(response, other.employee_code)
                self.assertNotContains(response, self.employee.employee_code)

    def test_deactivate_via_get_is_rejected(self):
        self.client.force_login(self.staff_user)

        response = self.client.get(
            reverse("employees:deactivate", args=[self.employee.pk])
        )

        self.assertEqual(response.status_code, 405)
        self.employee.refresh_from_db()
        self.assertTrue(self.employee.is_active)

    def test_deactivate_via_post_deactivates_employee_and_user(self):
        self.client.force_login(self.staff_user)

        response = self.client.post(
            reverse("employees:deactivate", args=[self.employee.pk])
        )

        self.assertRedirects(
            response,
            reverse("employees:detail", args=[self.employee.pk]),
        )
        self.employee.refresh_from_db()
        self.employee.user.refresh_from_db()
        self.assertFalse(self.employee.is_active)
        self.assertFalse(self.employee.user.is_active)

    def test_activate_via_post_activates_employee_and_user(self):
        self.employee.is_active = False
        self.employee.save(update_fields=["is_active", "updated_at"])
        self.client.force_login(self.staff_user)

        response = self.client.post(
            reverse("employees:activate", args=[self.employee.pk])
        )

        self.assertRedirects(
            response,
            reverse("employees:detail", args=[self.employee.pk]),
        )
        self.employee.refresh_from_db()
        self.employee.user.refresh_from_db()
        self.assertTrue(self.employee.is_active)
        self.assertTrue(self.employee.user.is_active)

    def test_pin_reset_hashes_new_pin_without_displaying_it(self):
        original_hash = self.employee.pin_hash
        self.client.force_login(self.staff_user)

        response = self.client.post(
            reverse("employees:reset_pin", args=[self.employee.pk]),
            {"new_pin": "5678", "confirm_new_pin": "5678"},
            follow=True,
        )

        self.employee.refresh_from_db()
        self.assertNotEqual(self.employee.pin_hash, original_hash)
        self.assertNotEqual(self.employee.pin_hash, "5678")
        self.assertTrue(self.employee.check_pin("5678"))
        self.assertNotContains(response, "5678")

    def test_pin_reset_sets_must_change_pin(self):
        self.employee.must_change_pin = False
        self.employee.save(update_fields=["must_change_pin", "updated_at"])
        self.client.force_login(self.staff_user)

        self.client.post(
            reverse("employees:reset_pin", args=[self.employee.pk]),
            {"new_pin": "5678", "confirm_new_pin": "5678"},
        )

        self.employee.refresh_from_db()
        self.assertTrue(self.employee.must_change_pin)

    def test_employee_edit_updates_employee_and_linked_user(self):
        self.client.force_login(self.staff_user)
        response = self.client.post(
            reverse("employees:edit", args=[self.employee.pk]),
            {
                "first_name": "Updated",
                "last_name": "Name",
                "employee_code": " emp009 ",
                "department": self.department.pk,
                "shift": self.shift.pk,
                "factory_site": self.site.pk,
                "phone_number": "555-0100",
                "employment_start_date": "2026-08-02",
                "is_active": "on",
            },
        )

        self.assertRedirects(
            response,
            reverse("employees:detail", args=[self.employee.pk]),
        )
        self.employee.refresh_from_db()
        self.employee.user.refresh_from_db()
        self.assertEqual(self.employee.employee_code, "EMP009")
        self.assertEqual(self.employee.phone_number, "555-0100")
        self.assertEqual(self.employee.user.first_name, "Updated")
        self.assertEqual(self.employee.user.last_name, "Name")

    def test_employee_detail_never_displays_pin_hash(self):
        self.client.force_login(self.staff_user)

        response = self.client.get(
            reverse("employees:detail", args=[self.employee.pk])
        )

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, self.employee.pin_hash)
        self.assertNotContains(response, "pin_hash")
