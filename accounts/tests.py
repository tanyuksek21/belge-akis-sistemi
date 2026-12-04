from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .forms import UnitUpdateForm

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


class UnitManagementTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = Unit.objects.create_user("yon", password="x-Gizli-123", display_name="Yönetici", kind=Unit.Kind.ADMIN)
        cls.plain = Unit.objects.create_user("birim", password="x-Gizli-123", display_name="Birim")
        cls.student = Unit.objects.create_user(
            "ogr", password="x-Gizli-123", display_name="Öğrenci Bir", kind=Unit.Kind.STUDENT
        )

    def test_anonymous_redirected_and_non_admin_forbidden(self):
        urls = [
            reverse("unit_list"),
            reverse("unit_create"),
            reverse("unit_update", args=[self.plain.pk]),
            reverse("unit_set_password", args=[self.plain.pk]),
        ]
        for url in urls:
            self.assertRedirects(self.client.get(url), f"{reverse('login')}?next={url}")
        self.client.force_login(self.plain)
        for url in urls:
            self.assertEqual(self.client.get(url).status_code, 403, url)
        self.assertEqual(
            self.client.post(urls[1], {"username": "x"}).status_code, 403
        )

    def test_list_filter_search_and_pagination(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse("unit_list"), {"tur": "STUDENT"})
        self.assertEqual([u.username for u in response.context["page"]], ["ogr"])
        response = self.client.get(reverse("unit_list"), {"q": "Birim"})
        self.assertEqual([u.username for u in response.context["page"]], ["birim"])
        for i in range(30):
            Unit.objects.create_user(f"toplu{i:02d}", kind=Unit.Kind.STUDENT)
        response = self.client.get(reverse("unit_list"), {"tur": "STUDENT"})
        self.assertEqual(len(response.context["page"]), 25)
        self.assertContains(response, "tur=STUDENT&amp;page=2")
        with self.assertNumQueries(5):
            self.client.get(reverse("unit_list"), {"tur": "STUDENT", "page": 2})

    def test_create_unit(self):
        self.client.force_login(self.admin)
        response = self.client.post(
            reverse("unit_create"),
            {
                "username": "yeni",
                "display_name": "Yeni Birim",
                "kind": Unit.Kind.UNIT,
                "password1": "Cok-Guclu-Sifre-77",
                "password2": "Cok-Guclu-Sifre-77",
            },
        )
        self.assertRedirects(response, reverse("unit_list"))
        unit = Unit.objects.get(username="yeni")
        self.assertTrue(unit.check_password("Cok-Guclu-Sifre-77"))
        self.assertEqual(unit.display_name, "Yeni Birim")

    def test_create_unit_rejects_weak_or_mismatched_password(self):
        self.client.force_login(self.admin)
        base = {"username": "zayif", "display_name": "Zayıf", "kind": Unit.Kind.UNIT}
        for p1, p2 in (("12345678", "12345678"), ("Cok-Guclu-Sifre-77", "Baska-Sifre-88")):
            response = self.client.post(reverse("unit_create"), {**base, "password1": p1, "password2": p2})
            self.assertEqual(response.status_code, 200)
        self.assertFalse(Unit.objects.filter(username="zayif").exists())

    def test_update_unit(self):
        self.client.force_login(self.admin)
        response = self.client.post(
            reverse("unit_update", args=[self.plain.pk]),
            {"display_name": "Yeni Ad", "kind": Unit.Kind.STUDENT},
        )
        self.assertRedirects(response, reverse("unit_list"))
        self.plain.refresh_from_db()
        self.assertEqual(self.plain.display_name, "Yeni Ad")
        self.assertEqual(self.plain.kind, Unit.Kind.STUDENT)
        self.assertFalse(self.plain.is_active)

    def test_set_password(self):
        self.client.force_login(self.admin)
        response = self.client.post(
            reverse("unit_set_password", args=[self.plain.pk]),
            {"new_password1": "Sifirlanan-Sifre-55", "new_password2": "Sifirlanan-Sifre-55"},
        )
        self.assertRedirects(response, reverse("unit_list"))
        self.plain.refresh_from_db()
        self.assertTrue(self.plain.check_password("Sifirlanan-Sifre-55"))

    def test_admin_cannot_lock_self_out(self):
        self.client.force_login(self.admin)
        response = self.client.post(
            reverse("unit_update", args=[self.admin.pk]),
            {"display_name": "Yönetici 2", "kind": Unit.Kind.UNIT},
        )
        self.assertRedirects(response, reverse("unit_list"))
        self.admin.refresh_from_db()
        self.assertEqual(self.admin.display_name, "Yönetici 2")
        self.assertEqual(self.admin.kind, Unit.Kind.ADMIN)
        self.assertTrue(self.admin.is_active)

    def test_admin_can_deactivate_others(self):
        self.client.force_login(self.admin)
        self.client.post(reverse("unit_update", args=[self.plain.pk]), {"display_name": "Birim", "kind": "UNIT"})
        self.plain.refresh_from_db()
        self.assertFalse(self.plain.is_active)

    def test_deactivated_unit_cannot_log_in(self):
        self.plain.is_active = False
        self.plain.save()
        self.assertFalse(self.client.login(username="birim", password="x-Gizli-123"))

    def test_search_matches_username_and_display_name(self):
        Unit.objects.create_user("kod42", password="x", display_name="Rektörlük Ofisi")
        self.client.force_login(self.admin)
        by_name = self.client.get(reverse("unit_list"), {"q": "Rektörlük"})
        self.assertEqual([u.username for u in by_name.context["page"]], ["kod42"])
        by_username = self.client.get(reverse("unit_list"), {"q": "kod4"})
        self.assertEqual([u.username for u in by_username.context["page"]], ["kod42"])

    def test_create_unit_rejects_case_insensitive_duplicate_username(self):
        Unit.objects.create_user("ogrenci_isleri", password="x-Gizli-123", display_name="Öğrenci İşleri")
        self.client.force_login(self.admin)
        response = self.client.post(
            reverse("unit_create"),
            {
                "username": "Ogrenci_Isleri",
                "display_name": "Başka",
                "kind": Unit.Kind.UNIT,
                "password1": "Cok-Guclu-Sifre-77",
                "password2": "Cok-Guclu-Sifre-77",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "zaten kullanılıyor")
        self.assertEqual(Unit.objects.filter(username__iexact="ogrenci_isleri").count(), 1)

    def test_own_password_link_goes_to_password_change(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse("unit_set_password", args=[self.admin.pk]))
        self.assertRedirects(response, reverse("password_change"))
        response = self.client.post(
            reverse("unit_set_password", args=[self.admin.pk]),
            {"new_password1": "Yeni-Sifre-456", "new_password2": "Yeni-Sifre-456"},
        )
        self.assertRedirects(response, reverse("password_change"))
        self.admin.refresh_from_db()
        self.assertTrue(self.admin.check_password("x-Gizli-123"))

    def test_list_links_own_row_to_password_change(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse("unit_list"))
        self.assertContains(response, reverse("password_change"))
        self.assertNotContains(response, reverse("unit_set_password", args=[self.admin.pk]))
        self.assertContains(response, reverse("unit_set_password", args=[self.plain.pk]))

    def test_session_survives_own_password_change(self):
        self.client.force_login(self.admin)
        self.client.post(
            reverse("password_change"),
            {"old_password": "x-Gizli-123", "new_password1": "Yeni-Sifre-456", "new_password2": "Yeni-Sifre-456"},
        )
        self.assertEqual(self.client.get(reverse("unit_list")).status_code, 200)

    def test_last_active_admin_cannot_be_removed(self):
        form = UnitUpdateForm(
            {"display_name": "Yönetici", "kind": Unit.Kind.UNIT, "is_active": "on"}, instance=self.admin
        )
        self.assertTrue(form.is_valid())
        self.assertFalse(form.save_keeping_an_admin())
        self.assertIn("aktif yönetici kalmayacağı", form.non_field_errors()[0])
        self.admin.refresh_from_db()
        self.assertEqual(self.admin.kind, Unit.Kind.ADMIN)

    def test_last_active_admin_cannot_be_deactivated(self):
        form = UnitUpdateForm({"display_name": "Yönetici", "kind": Unit.Kind.ADMIN}, instance=self.admin)
        self.assertTrue(form.is_valid())
        self.assertFalse(form.save_keeping_an_admin())
        self.admin.refresh_from_db()
        self.assertTrue(self.admin.is_active)

    def test_admin_change_allowed_when_another_active_admin_remains(self):
        Unit.objects.create_superuser("root", password="x")
        form = UnitUpdateForm({"display_name": "Yönetici", "kind": Unit.Kind.UNIT}, instance=self.admin)
        self.assertTrue(form.is_valid())
        self.assertTrue(form.save_keeping_an_admin())
        self.admin.refresh_from_db()
        self.assertEqual(self.admin.kind, Unit.Kind.UNIT)

    def test_non_superuser_admin_cannot_manage_superuser(self):
        root = Unit.objects.create_superuser("root", password="x-Gizli-123", display_name="Kök")
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(reverse("unit_update", args=[root.pk])).status_code, 403)
        response = self.client.post(
            reverse("unit_update", args=[root.pk]), {"display_name": "Ele geçirildi", "kind": "UNIT"}
        )
        self.assertEqual(response.status_code, 403)
        response = self.client.post(
            reverse("unit_set_password", args=[root.pk]),
            {"new_password1": "Ele-Gecirildi-99", "new_password2": "Ele-Gecirildi-99"},
        )
        self.assertEqual(response.status_code, 403)
        root.refresh_from_db()
        self.assertEqual(root.display_name, "Kök")
        self.assertTrue(root.check_password("x-Gizli-123"))
        self.assertNotContains(self.client.get(reverse("unit_list")), reverse("unit_update", args=[root.pk]))

    def test_superuser_can_manage_superuser(self):
        root = Unit.objects.create_superuser("root", password="x-Gizli-123", display_name="Kök")
        other = Unit.objects.create_superuser("root2", password="x-Gizli-123", display_name="Kök 2")
        self.client.force_login(root)
        response = self.client.post(
            reverse("unit_set_password", args=[other.pk]),
            {"new_password1": "Sifirlanan-Sifre-55", "new_password2": "Sifirlanan-Sifre-55"},
        )
        self.assertRedirects(response, reverse("unit_list"))

    def test_non_admin_post_forbidden_and_data_unchanged(self):
        self.client.force_login(self.plain)
        response = self.client.post(
            reverse("unit_update", args=[self.student.pk]), {"display_name": "Değişti", "kind": "ADMIN"}
        )
        self.assertEqual(response.status_code, 403)
        self.student.refresh_from_db()
        self.assertEqual(self.student.display_name, "Öğrenci Bir")
        self.assertEqual(self.student.kind, Unit.Kind.STUDENT)
        response = self.client.post(
            reverse("unit_set_password", args=[self.student.pk]),
            {"new_password1": "Sifirlanan-Sifre-55", "new_password2": "Sifirlanan-Sifre-55"},
        )
        self.assertEqual(response.status_code, 403)
        self.assertTrue(Unit.objects.get(pk=self.student.pk).check_password("x-Gizli-123"))


class PasswordChangeTests(TestCase):
    def test_unit_changes_own_password(self):
        unit = Unit.objects.create_user("birim", password="Eski-Sifre-123", display_name="Birim")
        self.client.force_login(unit)
        self.assertEqual(self.client.get(reverse("password_change")).status_code, 200)
        response = self.client.post(
            reverse("password_change"),
            {
                "old_password": "Eski-Sifre-123",
                "new_password1": "Yeni-Sifre-456",
                "new_password2": "Yeni-Sifre-456",
            },
        )
        self.assertRedirects(response, reverse("inbox"))
        unit.refresh_from_db()
        self.assertTrue(unit.check_password("Yeni-Sifre-456"))

    def test_anonymous_redirected(self):
        url = reverse("password_change")
        self.assertRedirects(self.client.get(url), f"{reverse('login')}?next={url}")


class NavigationTests(TestCase):
    def test_menu_by_role(self):
        admin = Unit.objects.create_user("yon", password="x", kind=Unit.Kind.ADMIN)
        plain = Unit.objects.create_user("birim", password="x")
        self.client.force_login(plain)
        response = self.client.get(reverse("inbox"))
        self.assertContains(response, "Gelen Kutusu")
        self.assertContains(response, "Şifre değiştir")
        self.assertNotContains(response, reverse("flow_list"))
        self.assertNotContains(response, reverse("unit_list"))
        self.client.force_login(admin)
        response = self.client.get(reverse("unit_list"))
        self.assertContains(response, reverse("flow_list"))
        self.assertContains(response, 'href="%s" class="active"' % reverse("unit_list"))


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
