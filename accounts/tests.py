from unittest import mock

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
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


class PasswordFailureCounterTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.unit = Unit.objects.create_user("birim", password="dogru-Sifre-1", display_name="Birim")

    def wrong_change(self, client):
        return client.post(
            reverse("password_change"),
            {"old_password": "yanlis", "new_password1": "Yeni-Sifre-456", "new_password2": "Yeni-Sifre-456"},
        )

    def failures(self):
        return Unit.objects.get(pk=self.unit.pk).password_failures

    @override_settings(SIGN_MAX_FAILURES=3)
    def test_password_change_limit_counts_across_sessions(self):
        clients = [Client() for _ in range(3)]
        for client in clients:
            client.force_login(self.unit)
        self.wrong_change(clients[0])
        self.wrong_change(clients[1])
        self.assertEqual(self.failures(), 2)
        response = self.wrong_change(clients[2])
        self.assertRedirects(response, reverse("login"), fetch_redirect_response=False)
        self.assertNotIn("_auth_user_id", clients[2].session)
        self.assertEqual(self.failures(), 0)
        self.assertContains(clients[2].get(reverse("login")), "yanlış eski şifre")

    def test_password_change_shows_remaining_attempts(self):
        self.client.force_login(self.unit)
        response = self.wrong_change(self.client)
        self.assertContains(response, "Kalan deneme hakkı: 4")

    def test_missing_old_password_is_not_counted(self):
        self.client.force_login(self.unit)
        self.client.post(reverse("password_change"), {"new_password1": "a", "new_password2": "a"})
        self.assertEqual(self.failures(), 0)

    def test_successful_login_resets_counter(self):
        Unit.objects.filter(pk=self.unit.pk).update(password_failures=3)
        self.client.post(reverse("login"), {"username": "birim", "password": "dogru-Sifre-1"})
        self.assertEqual(self.failures(), 0)

    def test_successful_password_change_resets_counter(self):
        self.client.force_login(self.unit)
        self.wrong_change(self.client)
        self.client.post(
            reverse("password_change"),
            {"old_password": "dogru-Sifre-1", "new_password1": "Yeni-Sifre-456", "new_password2": "Yeni-Sifre-456"},
        )
        self.assertEqual(self.failures(), 0)


class UnitAdminGuardTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.root = Unit.objects.create_superuser("root", password="x-Gizli-123")
        cls.plain = Unit.objects.create_user("birim", password="x-Gizli-123", display_name="Birim")

    def admin_form(self, unit, **data):
        from django.contrib import admin

        base = {"username": unit.username, "date_joined": "2024-01-01 00:00:00", "kind": unit.kind}
        base.update(data)
        return admin.site._registry[Unit].form(base, instance=Unit.objects.get(pk=unit.pk))

    def test_delete_is_disabled(self):
        self.client.force_login(self.root)
        url = reverse("admin:accounts_unit_delete", args=[self.plain.pk])
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.client.post(url, {"post": "yes"}).status_code, 403)
        self.assertTrue(Unit.objects.filter(pk=self.plain.pk).exists())
        changelist = self.client.get(reverse("admin:accounts_unit_changelist"))
        self.assertNotContains(changelist, "delete_selected")
        response = self.client.post(
            reverse("admin:accounts_unit_changelist"),
            {"action": "delete_selected", "_selected_action": [self.plain.pk], "post": "yes"},
        )
        self.assertTrue(Unit.objects.filter(pk=self.plain.pk).exists())
        self.assertNotEqual(response.status_code, 500)

    def test_last_active_admin_cannot_be_deactivated_or_demoted(self):
        for data in (
            {"is_superuser": "on", "is_active": ""},
            {"is_superuser": "", "is_active": "on"},
            {"is_superuser": "", "is_active": ""},
        ):
            form = self.admin_form(self.root, **{k: v for k, v in data.items() if v})
            self.assertFalse(form.is_valid(), data)
            self.assertIn("aktif yönetici kalmayacağı", " ".join(form.non_field_errors()))

    def test_admin_change_allowed_when_another_admin_remains(self):
        Unit.objects.create_user("yon", password="x", kind=Unit.Kind.ADMIN)
        form = self.admin_form(self.root, is_active="on")
        self.assertTrue(form.is_valid(), form.errors)

    def test_non_admin_edit_is_unaffected(self):
        form = self.admin_form(self.plain, is_active="on")
        self.assertTrue(form.is_valid(), form.errors)

    def test_own_record_guarded_fields_are_read_only(self):
        self.client.force_login(self.root)
        own = self.client.get(reverse("admin:accounts_unit_change", args=[self.root.pk]))
        fields = own.context["adminform"].form.fields
        for name in ("is_active", "is_superuser", "kind"):
            self.assertNotIn(name, fields)
        other = self.client.get(reverse("admin:accounts_unit_change", args=[self.plain.pk]))
        fields = other.context["adminform"].form.fields
        for name in ("is_active", "is_superuser", "kind"):
            self.assertIn(name, fields)


class UnitDeleteTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = Unit.objects.create_user("yon", password="x-Gizli-123", display_name="Yönetici", kind=Unit.Kind.ADMIN)
        cls.target = Unit.objects.create_user("yanlis", password="x-Gizli-123", display_name="Yanlış Açılan")
        cls.other = Unit.objects.create_user("diger", password="x-Gizli-123", display_name="Diğer")

    def url(self, unit=None):
        return reverse("unit_delete", args=[(unit or self.target).pk])

    def delete(self, unit=None):
        self.client.force_login(self.admin)
        return self.client.post(self.url(unit))

    def assertRefused(self, response, text=None, unit=None):
        self.assertEqual(response.status_code, 200)
        self.assertTrue(Unit.objects.filter(pk=(unit or self.target).pk).exists())
        self.assertContains(response, "pasife alın")
        if text:
            self.assertContains(response, text)

    def make_flow(self, **extra):
        from flows.models import Flow

        flow = Flow.objects.create(name="Akış", start_unit=extra.pop("start", self.other), **extra)
        flow.units.add(self.other)
        return flow

    def make_document(self, **extra):
        from documents.models import Document

        values = {"flow": self.make_flow(), "reference": "123", "created_by": self.other, "current_unit": self.other}
        values.update(extra)
        return Document.objects.create(**values)

    def make_version(self, document, by):
        from documents.models import DocumentVersion

        return DocumentVersion.objects.create(
            document=document, number=0, file="x.pdf", original_filename="x.pdf", size=1, sha256="0" * 64,
            created_by=by, action=DocumentVersion.Action.UPLOAD,
        )

    def test_clean_unit_is_deleted(self):
        response = self.delete()
        self.assertRedirects(response, reverse("unit_list"))
        self.assertFalse(Unit.objects.filter(pk=self.target.pk).exists())
        self.assertFalse(self.client.login(username="yanlis", password="x-Gizli-123"))

    def test_get_shows_confirmation_and_does_not_delete(self):
        self.client.force_login(self.admin)
        response = self.client.get(self.url())
        self.assertContains(response, "Bu işlem geri alınamaz")
        self.assertContains(response, "yanlis")
        self.assertContains(response, "Birimi sil</button>")
        self.assertTrue(Unit.objects.filter(pk=self.target.pk).exists())

    def test_get_of_blocked_unit_has_no_delete_button(self):
        self.make_document(created_by=self.target)
        self.client.force_login(self.admin)
        response = self.client.get(self.url())
        self.assertContains(response, "pasife alın")
        self.assertNotContains(response, "Birimi sil</button>")

    def test_csrf_enforced(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.admin)
        self.assertEqual(client.post(self.url()).status_code, 403)
        self.assertTrue(Unit.objects.filter(pk=self.target.pk).exists())

    def test_anonymous_and_non_admin(self):
        self.assertRedirects(self.client.post(self.url()), f"{reverse('login')}?next={self.url()}")
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(self.url()).status_code, 403)
        self.assertEqual(self.client.post(self.url()).status_code, 403)
        self.assertTrue(Unit.objects.filter(pk=self.target.pk).exists())

    def test_cannot_delete_self(self):
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(self.url(self.admin)), "Kendi hesabınızı silemezsiniz")
        response = self.client.post(self.url(self.admin))
        self.assertContains(response, "Kendi hesabınızı silemezsiniz")
        self.assertTrue(Unit.objects.filter(pk=self.admin.pk).exists())

    def test_last_active_admin_guard_blocks_deletion(self):
        # İstek yapan yönetici kendisi kaldığı için normalde ulaşılamaz; yardımcıyı yanıltarak denetim doğrulanır.
        with mock.patch("accounts.views.an_active_admin_remains", return_value=False):
            response = self.delete()
        self.assertRefused(response, "aktif yönetici kalmayacağı")

    def test_only_active_admin_protected_via_guard(self):
        from .forms import an_active_admin_remains

        self.assertFalse(an_active_admin_remains(self.admin.pk, False, False))
        Unit.objects.create_user("yon4", password="x", kind=Unit.Kind.ADMIN)
        self.assertTrue(an_active_admin_remains(self.admin.pk, False, False))

    def test_blocked_by_created_document(self):
        self.make_document(created_by=self.target)
        self.assertRefused(self.delete(), "başlattığı belge")

    def test_blocked_by_held_document(self):
        self.make_document(current_unit=self.target)
        self.assertRefused(self.delete(), "elinde tuttuğu belge")

    def test_blocked_by_completed_document_too(self):
        from documents.models import Document

        self.make_document(created_by=self.target, status=Document.Status.COMPLETED)
        self.assertRefused(self.delete(), "başlattığı belge")

    def test_blocked_by_version_author(self):
        self.make_version(self.make_document(), self.target)
        self.assertRefused(self.delete(), "belge versiyonu")

    def _movement(self, **units):
        from documents.models import Movement

        document = self.make_document()
        version = self.make_version(document, self.other)
        values = {"document": document, "from_unit": self.other, "to_unit": self.other, "version": version,
                  "kind": Movement.Kind.FORWARD}
        values.update(units)
        return Movement.objects.create(**values)

    def test_blocked_by_movement_sender(self):
        self._movement(from_unit=self.target)
        self.assertRefused(self.delete(), "gönderen olarak")

    def test_blocked_by_movement_receiver(self):
        self._movement(to_unit=self.target)
        self.assertRefused(self.delete(), "alan olarak")

    def test_blocked_by_movement_actor(self):
        self._movement(actor=self.target)
        self.assertRefused(self.delete(), "işlemi yapan olarak")

    def test_blocked_by_flow_start_unit(self):
        self.make_flow(start=self.target)
        self.assertRefused(self.delete(), "Önce akıştan çıkarın")

    def test_blocked_by_flow_participant(self):
        self.make_flow().units.add(self.target)
        self.assertRefused(self.delete(), "akışın katılımcısı")

    def test_blocked_by_transition_ends(self):
        from flows.models import FlowTransition

        flow = self.make_flow()
        flow.units.add(self.target)
        FlowTransition.objects.create(flow=flow, from_unit=self.other, to_unit=self.target)
        self.assertRefused(self.delete(), "alıcı uç")
        FlowTransition.objects.all().delete()
        FlowTransition.objects.create(flow=flow, from_unit=self.target, to_unit=self.other)
        self.assertRefused(self.delete(), "gönderen uç")

    def test_blocked_by_flow_creator(self):
        self.make_flow(created_by=self.target)
        self.assertRefused(self.delete(), "akışı oluşturan")

    def test_unit_with_notifications_is_deleted(self):
        from documents.models import Notification

        Notification.objects.create(recipient=self.target, document=self.make_document(), message="m")
        self.assertRedirects(self.delete(), reverse("unit_list"))
        self.assertFalse(Unit.objects.filter(pk=self.target.pk).exists())
        self.assertFalse(Notification.objects.exists())

    def test_protected_error_is_handled(self):
        from django.db.models import ProtectedError

        with mock.patch.object(Unit, "delete", side_effect=ProtectedError("x", [])):
            response = self.delete()
        self.assertRefused(response)

    def test_list_and_edit_pages_link_to_delete(self):
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(reverse("unit_list")), self.url())
        self.assertContains(self.client.get(reverse("unit_update", args=[self.target.pk])), self.url())
        self.assertNotContains(self.client.get(reverse("unit_list")), self.url(self.admin))

    def test_non_superuser_cannot_delete_superuser(self):
        root = Unit.objects.create_superuser("root", password="x")
        self.client.force_login(self.admin)
        self.assertEqual(self.client.post(self.url(root)).status_code, 403)
        self.assertTrue(Unit.objects.filter(pk=root.pk).exists())

    def test_blocked_by_admin_log_entry(self):
        from django.contrib.admin.models import CHANGE, LogEntry
        from django.contrib.contenttypes.models import ContentType

        LogEntry.objects.create(
            user=self.target, content_type=ContentType.objects.get_for_model(Unit),
            object_id=str(self.other.pk), object_repr="x", action_flag=CHANGE,
        )
        self.assertRefused(self.delete(), "Yönetim panelinde işlem kaydı var")

    def test_permission_is_rechecked_on_locked_row(self):
        from . import views

        real = Unit.objects.select_for_update

        def promote_then_lock(*args, **kwargs):
            Unit.objects.filter(pk=self.target.pk).update(is_superuser=True)
            return real(*args, **kwargs)

        self.client.force_login(self.admin)
        with mock.patch.object(views, "ensure_can_manage", wraps=views.ensure_can_manage) as guard:
            with mock.patch.object(Unit.objects, "select_for_update", side_effect=promote_then_lock):
                response = self.client.post(self.url())
        self.assertEqual(response.status_code, 403)
        self.assertEqual(guard.call_count, 2)
        self.assertTrue(Unit.objects.filter(pk=self.target.pk).exists())
