from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

Unit = get_user_model()


class UnitModelTests(TestCase):
    def test_create_and_str(self):
        unit = Unit.objects.create_user("ogrenci-isleri", password="x-Gizli-123", display_name="Öğrenci İşleri")
        self.assertEqual(str(unit), "Öğrenci İşleri")
        self.assertEqual(unit.kind, Unit.Kind.UNIT)

    def test_str_falls_back_to_username(self):
        unit = Unit.objects.create_user("kayit", password="x-Gizli-123")
        self.assertEqual(str(unit), "kayit")

    def test_is_admin_unit(self):
        admin_unit = Unit.objects.create_user("yon", password="x", kind=Unit.Kind.ADMIN)
        superuser = Unit.objects.create_superuser("root", password="x")
        regular = Unit.objects.create_user("birim", password="x")
        self.assertTrue(admin_unit.is_admin_unit)
        self.assertTrue(superuser.is_admin_unit)
        self.assertFalse(regular.is_admin_unit)


class AuthFlowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.unit = Unit.objects.create_user("birim1", password="dogru-Sifre-1", display_name="Birim Bir")

    def test_login_success(self):
        response = self.client.post(reverse("login"), {"username": "birim1", "password": "dogru-Sifre-1"}, follow=True)
        self.assertRedirects(response, reverse("inbox"))
        self.assertContains(response, "Birim Bir")

    def test_login_wrong_password(self):
        response = self.client.post(reverse("login"), {"username": "birim1", "password": "yanlis"})
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_logout_requires_post_and_works(self):
        self.client.force_login(self.unit)
        self.assertEqual(self.client.get(reverse("logout")).status_code, 405)
        response = self.client.post(reverse("logout"))
        self.assertRedirects(response, reverse("login"))
        self.assertNotIn("_auth_user_id", self.client.session)
