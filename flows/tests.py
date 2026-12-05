import io
import os
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management import CommandError, call_command
from django.db import IntegrityError, connection, transaction
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from .forms import FlowTransitionsForm
from .models import Flow, FlowTransition, unit_sort_key

Unit = get_user_model()


def make_unit(username, display_name="", **extra):
    return Unit.objects.create_user(username, password="x-Gizli-123", display_name=display_name, **extra)


class FlowFixtureMixin:
    @classmethod
    def setUpTestData(cls):
        cls.admin = make_unit("yon", "Yönetici", kind=Unit.Kind.ADMIN)
        cls.plain = make_unit("birim", "Birim")
        cls.a = make_unit("a", "Öğrenci İşleri")
        cls.b = make_unit("b", "Sekreter")
        cls.c = make_unit("c", "Danışman")
        cls.d = make_unit("d", "Dışarıdaki")
        cls.flow = Flow.objects.create(name="Test Akışı", start_unit=cls.a)
        cls.flow.units.set([cls.a, cls.b, cls.c])
        FlowTransition.objects.create(flow=cls.flow, from_unit=cls.a, to_unit=cls.b)
        FlowTransition.objects.create(flow=cls.flow, from_unit=cls.b, to_unit=cls.c)
        FlowTransition.objects.create(flow=cls.flow, from_unit=cls.b, to_unit=cls.a)


class FlowModelTests(FlowFixtureMixin, TestCase):
    def test_allowed_targets_sorted_and_scoped(self):
        self.assertEqual(list(self.flow.allowed_targets(self.b)), [self.c, self.a])
        self.assertEqual(list(self.flow.allowed_targets(self.c)), [])
        self.assertEqual(list(self.flow.allowed_targets(self.d)), [])

    def test_allowed_targets_ignores_other_flows(self):
        other = Flow.objects.create(name="Diğer", start_unit=self.a)
        other.units.set([self.a, self.b, self.c])
        FlowTransition.objects.create(flow=other, from_unit=self.a, to_unit=self.c)
        self.assertEqual(list(self.flow.allowed_targets(self.a)), [self.b])
        self.assertEqual(list(other.allowed_targets(self.a)), [self.c])

    def test_can_send(self):
        self.assertTrue(self.flow.can_send(self.a, self.b))
        self.assertFalse(self.flow.can_send(self.b, self.b))
        self.assertFalse(self.flow.can_send(self.c, self.a))

    def test_units_without_return_path(self):
        self.assertEqual(list(self.flow.units_without_return_path()), [self.c])
        FlowTransition.objects.create(flow=self.flow, from_unit=self.c, to_unit=self.b)
        self.assertEqual(list(self.flow.units_without_return_path()), [])

    def test_units_without_return_path_handles_cycles_and_unreachable_units(self):
        self.flow.transitions.filter(from_unit=self.b, to_unit=self.a).delete()
        FlowTransition.objects.create(flow=self.flow, from_unit=self.c, to_unit=self.b)
        self.assertEqual(list(self.flow.units_without_return_path()), [self.c, self.b])
        self.flow.units.add(self.d)
        self.assertNotIn(self.d, self.flow.units_without_return_path())
        FlowTransition.objects.create(flow=self.flow, from_unit=self.c, to_unit=self.a)
        self.assertEqual(list(self.flow.units_without_return_path()), [])

    def test_unreachable_units(self):
        self.assertEqual(list(self.flow.unreachable_units()), [])
        self.flow.transitions.filter(from_unit=self.a).delete()
        self.assertEqual(list(self.flow.unreachable_units()), [self.c, self.b])

    def test_self_transition_rejected_by_database(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            FlowTransition.objects.create(flow=self.flow, from_unit=self.a, to_unit=self.a)

    def test_duplicate_transition_rejected_by_database(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            FlowTransition.objects.create(flow=self.flow, from_unit=self.a, to_unit=self.b)

    def test_clean_rejects_self_transition(self):
        transition = FlowTransition(flow=self.flow, from_unit=self.a, to_unit=self.a)
        with self.assertRaises(ValidationError):
            transition.full_clean()

    def test_clean_rejects_non_participant(self):
        for transition in (
            FlowTransition(flow=self.flow, from_unit=self.a, to_unit=self.d),
            FlowTransition(flow=self.flow, from_unit=self.d, to_unit=self.a),
        ):
            with self.assertRaises(ValidationError):
                transition.full_clean()

    def test_clean_accepts_valid_transition(self):
        FlowTransition(flow=self.flow, from_unit=self.c, to_unit=self.a).full_clean()

    def test_flow_name_unique(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            Flow.objects.create(name="Test Akışı", start_unit=self.a)


class AccessTests(FlowFixtureMixin, TestCase):
    def urls(self):
        return [
            reverse("flow_list"),
            reverse("flow_create"),
            reverse("flow_update", args=[self.flow.pk]),
            reverse("flow_transitions", args=[self.flow.pk]),
            reverse("flow_delete", args=[self.flow.pk]),
        ]

    def test_anonymous_redirected_to_login(self):
        for url in self.urls():
            response = self.client.get(url)
            self.assertRedirects(response, f"{reverse('login')}?next={url}", msg_prefix=url)

    def test_non_admin_gets_403(self):
        self.client.force_login(self.plain)
        for url in self.urls():
            self.assertEqual(self.client.get(url).status_code, 403, url)
        self.assertEqual(self.client.post(reverse("flow_delete", args=[self.flow.pk])).status_code, 403)
        self.assertTrue(Flow.objects.filter(pk=self.flow.pk).exists())

    def test_non_admin_post_gets_403_and_changes_nothing(self):
        self.client.force_login(self.plain)
        before_transitions = set(self.flow.transitions.values_list("pk", flat=True))
        payload = {"name": "Ele geçirildi", "start_unit": self.b.pk, "units": [self.b.pk], "is_active": "on"}
        self.assertEqual(self.client.post(reverse("flow_create"), payload).status_code, 403)
        self.assertFalse(Flow.objects.filter(name="Ele geçirildi").exists())
        self.assertEqual(self.client.post(reverse("flow_update", args=[self.flow.pk]), payload).status_code, 403)
        self.assertEqual(
            self.client.post(reverse("flow_transitions", args=[self.flow.pk]), {f"to_{self.a.pk}": [self.c.pk]}).status_code,
            403,
        )
        self.flow.refresh_from_db()
        self.assertEqual(self.flow.name, "Test Akışı")
        self.assertEqual(self.flow.start_unit, self.a)
        self.assertEqual(set(self.flow.units.all()), {self.a, self.b, self.c})
        self.assertEqual(set(self.flow.transitions.values_list("pk", flat=True)), before_transitions)

    def test_admin_sees_pages(self):
        self.client.force_login(self.admin)
        for url in self.urls():
            self.assertEqual(self.client.get(url).status_code, 200, url)

    def test_list_shows_flow(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse("flow_list"))
        self.assertContains(response, "Test Akışı")
        self.assertContains(response, "Öğrenci İşleri")


class FlowDesignTests(FlowFixtureMixin, TestCase):
    def setUp(self):
        self.client.force_login(self.admin)

    def test_transitions_page_warns_about_units_without_return_path(self):
        url = reverse("flow_transitions", args=[self.flow.pk])
        response = self.client.get(url)
        self.assertContains(response, "başlangıç birimine dönemez ve tamamlanamaz")
        self.assertEqual(response.context["no_return"], [self.c])
        saved = self.client.post(url, {f"to_{self.a.pk}": [self.b.pk], f"to_{self.b.pk}": [self.c.pk]})
        self.assertRedirects(saved, url)
        self.assertEqual(self.flow.transitions.count(), 2)
        FlowTransition.objects.create(flow=self.flow, from_unit=self.c, to_unit=self.a)
        self.assertNotContains(self.client.get(url), "başlangıç birimine dönemez")

    def test_create_flow_and_save_transitions_end_to_end(self):
        response = self.client.post(
            reverse("flow_create"),
            {
                "name": "Yeni Akış",
                "description": "Deneme",
                "start_unit": self.a.pk,
                "units": [self.b.pk, self.c.pk],
                "is_active": "on",
            },
        )
        flow = Flow.objects.get(name="Yeni Akış")
        self.assertRedirects(response, reverse("flow_transitions", args=[flow.pk]))
        self.assertEqual(flow.created_by, self.admin)
        self.assertEqual(set(flow.units.all()), {self.a, self.b, self.c})

        url = reverse("flow_transitions", args=[flow.pk])
        response = self.client.post(
            url,
            {
                f"to_{self.a.pk}": [self.b.pk],
                f"to_{self.b.pk}": [self.c.pk, self.a.pk],
            },
        )
        self.assertRedirects(response, url)
        self.assertEqual(
            set(flow.transitions.values_list("from_unit_id", "to_unit_id")),
            {(self.a.pk, self.b.pk), (self.b.pk, self.c.pk), (self.b.pk, self.a.pk)},
        )

        response = self.client.get(url)
        self.assertContains(response, "Sekreter</strong> &rarr; Danışman, Öğrenci İşleri")
        self.assertNotContains(response, "ulaşılamayan")

        self.client.post(url, {f"to_{self.a.pk}": [self.b.pk]})
        self.assertEqual(flow.transitions.count(), 1)

    def test_transitions_page_warns(self):
        flow = Flow.objects.create(name="Uyarılı", start_unit=self.a)
        flow.units.set([self.a, self.b])
        response = self.client.get(reverse("flow_transitions", args=[flow.pk]))
        self.assertContains(response, "hiç çıkış tanımlı değil")
        self.assertContains(response, "ulaşılamayan")

    def test_start_unit_added_to_participants(self):
        self.client.post(
            reverse("flow_create"),
            {"name": "Başlangıçsız", "start_unit": self.a.pk, "units": [self.b.pk], "is_active": "on"},
        )
        flow = Flow.objects.get(name="Başlangıçsız")
        self.assertIn(self.a, flow.units.all())

    def test_non_participant_id_rejected(self):
        url = reverse("flow_transitions", args=[self.flow.pk])
        before = set(self.flow.transitions.values_list("pk", flat=True))
        response = self.client.post(url, {f"to_{self.a.pk}": [self.d.pk]})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(set(self.flow.transitions.values_list("pk", flat=True)), before)

    def test_self_transition_rejected(self):
        url = reverse("flow_transitions", args=[self.flow.pk])
        before = self.flow.transitions.count()
        response = self.client.post(url, {f"to_{self.a.pk}": [self.a.pk]})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.flow.transitions.count(), before)

    def test_unknown_field_for_non_participant_ignored(self):
        url = reverse("flow_transitions", args=[self.flow.pk])
        self.client.post(url, {f"to_{self.d.pk}": [self.a.pk], f"to_{self.a.pk}": [self.b.pk]})
        self.assertFalse(self.flow.transitions.filter(from_unit=self.d).exists())

    def test_removed_participant_transitions_deleted(self):
        response = self.client.post(
            reverse("flow_update", args=[self.flow.pk]),
            {
                "name": "Test Akışı",
                "start_unit": self.a.pk,
                "units": [self.a.pk, self.b.pk],
                "is_active": "on",
            },
        )
        self.assertRedirects(response, reverse("flow_transitions", args=[self.flow.pk]))
        self.assertEqual(
            set(self.flow.transitions.values_list("from_unit_id", "to_unit_id")),
            {(self.a.pk, self.b.pk), (self.b.pk, self.a.pk)},
        )

    def test_update_adds_start_unit_missing_from_participants(self):
        response = self.client.post(
            reverse("flow_update", args=[self.flow.pk]),
            {"name": "Test Akışı", "start_unit": self.a.pk, "units": [self.b.pk, self.c.pk], "is_active": "on"},
        )
        self.assertRedirects(response, reverse("flow_transitions", args=[self.flow.pk]))
        self.assertEqual(set(self.flow.units.all()), {self.a, self.b, self.c})

    def test_update_start_unit_changed_to_non_participant(self):
        response = self.client.post(
            reverse("flow_update", args=[self.flow.pk]),
            {"name": "Test Akışı", "start_unit": self.d.pk, "units": [self.a.pk, self.b.pk], "is_active": "on"},
        )
        self.assertRedirects(response, reverse("flow_transitions", args=[self.flow.pk]))
        self.flow.refresh_from_db()
        self.assertEqual(self.flow.start_unit, self.d)
        self.assertEqual(set(self.flow.units.all()), {self.a, self.b, self.d})

    def test_inactive_unit_cannot_be_new_start_unit(self):
        self.d.is_active = False
        self.d.save()
        response = self.client.post(
            reverse("flow_update", args=[self.flow.pk]),
            {"name": "Test Akışı", "start_unit": self.d.pk, "units": [self.a.pk], "is_active": "on"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["form"].errors["start_unit"])
        self.flow.refresh_from_db()
        self.assertEqual(self.flow.start_unit, self.a)
        response = self.client.post(
            reverse("flow_create"),
            {"name": "Pasif Başlangıç", "start_unit": self.d.pk, "units": [self.d.pk], "is_active": "on"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Flow.objects.filter(name="Pasif Başlangıç").exists())

    def test_existing_inactive_start_unit_stays_selectable_on_edit(self):
        self.a.is_active = False
        self.a.save()
        response = self.client.get(reverse("flow_update", args=[self.flow.pk]))
        self.assertIn(self.a, response.context["form"].fields["start_unit"].queryset)
        response = self.client.post(
            reverse("flow_update", args=[self.flow.pk]),
            {"name": "Test Akışı", "start_unit": self.a.pk, "units": [self.a.pk, self.b.pk], "is_active": "on"},
        )
        self.assertRedirects(response, reverse("flow_transitions", args=[self.flow.pk]))

    def test_transitions_page_warns_about_inactive_units(self):
        url = reverse("flow_transitions", args=[self.flow.pk])
        self.assertNotContains(self.client.get(url), "pasif")
        self.c.is_active = False
        self.c.save()
        self.assertContains(self.client.get(url), "Pasif katılımcı birimler var")
        self.a.is_active = False
        self.a.save()
        self.assertContains(self.client.get(url), "Başlangıç birimi (Öğrenci İşleri) pasif")

    def test_transitions_double_submit_does_not_fail(self):
        url = reverse("flow_transitions", args=[self.flow.pk])
        form = FlowTransitionsForm(self.flow, {f"to_{self.a.pk}": [self.b.pk, self.c.pk]})
        self.assertTrue(form.is_valid())
        FlowTransition.objects.create(flow=self.flow, from_unit=self.a, to_unit=self.c)
        form.save()
        self.assertEqual(self.flow.transitions.filter(from_unit=self.a).count(), 2)
        response = self.client.post(url, {f"to_{self.a.pk}": [self.b.pk, self.c.pk]})
        self.assertRedirects(response, url)

    def test_transitions_save_ignores_participant_removed_meanwhile(self):
        form = FlowTransitionsForm(self.flow, {f"to_{self.a.pk}": [self.b.pk, self.c.pk]})
        self.assertTrue(form.is_valid())
        self.flow.units.remove(self.c)
        form.save()
        self.assertEqual(
            set(self.flow.transitions.filter(from_unit=self.a).values_list("to_unit_id", flat=True)),
            {self.b.pk},
        )

    def test_summary_and_cards_share_order(self):
        z = make_unit("zz", "Zeynep")
        e = make_unit("ee", "Çağla")
        self.flow.units.add(z, e)
        FlowTransition.objects.create(flow=self.flow, from_unit=z, to_unit=e)
        FlowTransition.objects.create(flow=self.flow, from_unit=self.a, to_unit=z)
        response = self.client.get(reverse("flow_transitions", args=[self.flow.pk]))
        card_order = [unit for unit, _ in response.context["form"].rows]
        self.assertEqual(card_order, sorted(card_order, key=unit_sort_key))
        summary_order = [unit for unit, _ in response.context["summary"]]
        self.assertEqual(summary_order, [u for u in card_order if u in summary_order])

    def test_duplicate_name_rejected(self):
        response = self.client.post(
            reverse("flow_create"),
            {"name": "Test Akışı", "start_unit": self.a.pk, "units": [self.a.pk]},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Flow.objects.filter(name="Test Akışı").count(), 1)

    def test_delete_requires_post(self):
        url = reverse("flow_delete", args=[self.flow.pk])
        self.assertContains(self.client.get(url), "Evet, sil")
        self.assertTrue(Flow.objects.filter(pk=self.flow.pk).exists())
        response = self.client.post(url)
        self.assertRedirects(response, reverse("flow_list"))
        self.assertFalse(Flow.objects.filter(pk=self.flow.pk).exists())
        self.assertEqual(FlowTransition.objects.count(), 0)


class SeedDemoTests(TestCase):
    def setUp(self):
        patcher = mock.patch.dict(os.environ)
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop("DEMO_PASSWORD", None)
        os.environ.pop("DEMO_ADMIN_PASSWORD", None)

    def run_seed(self, *args):
        out = io.StringIO()
        call_command("seed_demo", *args, stdout=out)
        return out.getvalue()

    def test_seed_is_idempotent_and_builds_flows(self):
        first = self.run_seed()
        self.assertIn("Rastgele şifre, yonetici", first)
        self.assertIn("Rastgele şifre, diğer", first)
        counts = (Unit.objects.count(), Flow.objects.count(), FlowTransition.objects.count())
        self.assertEqual(counts, (10, 3, 15))

        second = self.run_seed()
        self.assertNotIn("Rastgele şifre", second)
        self.assertEqual(
            (Unit.objects.count(), Flow.objects.count(), FlowTransition.objects.count()), counts
        )

        diploma = Flow.objects.get(name="Diploma Başvuru Formu")
        sek = Unit.objects.get(username="sekreter_bilgisayar")
        self.assertEqual(diploma.start_unit.username, "ogrenci_isleri")
        self.assertEqual(
            {u.username for u in diploma.allowed_targets(sek)},
            {"danisman_1", "danisman_2", "ogrenci_isleri"},
        )
        self.assertEqual(list(diploma.unreachable_units()), [])
        muafiyet = Flow.objects.get(name="Ders Muafiyet Dilekçesi")
        self.assertEqual([u.username for u in muafiyet.allowed_targets(sek)], ["bolum_baskani_bilgisayar"])
        self.assertTrue(muafiyet.can_send(Unit.objects.get(username="dekanlik"), diploma.start_unit))
        self.assertEqual(list(muafiyet.unreachable_units()), [])
        self.assertEqual(Unit.objects.get(username="yonetici").kind, Unit.Kind.ADMIN)
        self.assertEqual(Unit.objects.filter(kind=Unit.Kind.STUDENT).count(), 2)

    def test_random_mode_uses_separate_passwords(self):
        output = self.run_seed()
        lines = [line for line in output.splitlines() if line.startswith("Rastgele şifre")]
        self.assertEqual(len({line.rsplit(": ", 1)[1] for line in lines}), 2)
        by_label = {
            ("yonetici" in line): line.rsplit(": ", 1)[1]
            for line in output.splitlines()
            if line.startswith("Rastgele şifre")
        }
        self.assertTrue(Unit.objects.get(username="yonetici").check_password(by_label[True]))
        self.assertFalse(Unit.objects.get(username="yonetici").check_password(by_label[False]))
        self.assertTrue(Unit.objects.get(username="dekanlik").check_password(by_label[False]))

    def test_password_argument_used_and_existing_untouched(self):
        existing = make_unit("ogrenci_1", "Eski Ad")
        old_hash = existing.password
        output = self.run_seed("--password", "Deneme-Sifre-91")
        self.assertIn("Rastgele şifre, yonetici", output)
        self.assertNotIn("diğer", output)
        self.assertTrue(Unit.objects.get(username="dekanlik").check_password("Deneme-Sifre-91"))
        self.assertFalse(Unit.objects.get(username="yonetici").check_password("Deneme-Sifre-91"))
        existing.refresh_from_db()
        self.assertEqual(existing.password, old_hash)
        self.assertEqual(existing.display_name, "Eski Ad")

    def test_both_passwords_given_prints_nothing_random(self):
        output = self.run_seed("--password", "Deneme-Sifre-91", "--admin-password", "Yonetici-Sifre-17")
        self.assertNotIn("Rastgele", output)
        self.assertTrue(Unit.objects.get(username="yonetici").check_password("Yonetici-Sifre-17"))
        self.assertTrue(Unit.objects.get(username="danisman_1").check_password("Deneme-Sifre-91"))

    def test_environment_passwords_used(self):
        os.environ["DEMO_PASSWORD"] = "Ortam-Sifre-4321"
        os.environ["DEMO_ADMIN_PASSWORD"] = "Ortam-Yonetici-9876"
        output = self.run_seed()
        self.assertNotIn("Rastgele", output)
        self.assertTrue(Unit.objects.get(username="ogrenci_1").check_password("Ortam-Sifre-4321"))
        self.assertTrue(Unit.objects.get(username="yonetici").check_password("Ortam-Yonetici-9876"))

    def test_environment_password_only_gives_random_admin(self):
        os.environ["DEMO_PASSWORD"] = "Ortam-Sifre-4321"
        output = self.run_seed()
        self.assertIn("Rastgele şifre, yonetici", output)
        self.assertFalse(Unit.objects.get(username="yonetici").check_password("Ortam-Sifre-4321"))

    def test_weak_password_rejected_without_changes(self):
        for args in (("--password", "12345678"), ("--admin-password", "kisa")):
            with self.assertRaises(CommandError) as raised:
                self.run_seed(*args)
            self.assertIn("geçersiz", str(raised.exception))
        self.assertEqual(Unit.objects.count(), 0)

    def test_warns_about_unexpected_existing_units(self):
        make_unit("yonetici", "Yönetici", is_active=False)
        make_unit("ogrenci_1", "Öğrenci 1", kind=Unit.Kind.UNIT)
        output = self.run_seed()
        self.assertIn("yonetici zaten var ve pasif", output)
        self.assertIn("ogrenci_1 zaten var ama türü Birim", output)
        self.assertIn("yonetici zaten var ama türü Birim", output)
        self.assertIn("aktif yönetici yok", output)

    def test_no_warning_when_existing_units_match(self):
        self.run_seed()
        second = self.run_seed()
        self.assertNotIn("Uyarı", second)


class UnitDeletedDuringSaveTests(FlowFixtureMixin, TestCase):
    """Kayıt sırasında birim silinirse 500 yerine kullanıcı iletisi gösterilir."""

    GONE = "Birimlerden biri bu sırada silinmiş"

    def setUp(self):
        self.client.force_login(self.admin)

    def delete_then_lock(self, unit):
        from . import forms

        real = forms.lock_units

        def wrapper(unit_ids):
            Unit.objects.filter(pk=unit.pk).delete()
            return real(unit_ids)

        return mock.patch.object(forms, "lock_units", side_effect=wrapper)

    def test_flow_create_with_deleted_unit(self):
        data = {"name": "Yeni", "start_unit": self.a.pk, "units": [self.b.pk, self.d.pk], "is_active": "on"}
        with self.delete_then_lock(self.d):
            response = self.client.post(reverse("flow_create"), data)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.GONE)
        self.assertFalse(Flow.objects.filter(name="Yeni").exists())

    def test_flow_update_with_deleted_unit(self):
        data = {"name": "Test Akışı", "start_unit": self.a.pk, "units": [self.b.pk, self.d.pk], "is_active": "on"}
        with self.delete_then_lock(self.d):
            response = self.client.post(reverse("flow_update", args=[self.flow.pk]), data)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.GONE)
        self.assertNotIn(self.d.pk, set(self.flow.units.values_list("pk", flat=True)))

    def test_transitions_with_deleted_unit(self):
        url = reverse("flow_transitions", args=[self.flow.pk])
        with self.delete_then_lock(self.c):
            response = self.client.post(url, {f"to_{self.a.pk}": [self.b.pk, self.c.pk]})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.GONE)


class DiagramLayoutTests(TestCase):
    @staticmethod
    def overlap(a, b):
        return not (
            a["x"] + a["w"] <= b["x"] or b["x"] + b["w"] <= a["x"] or a["y"] + a["h"] <= b["y"] or b["y"] + b["h"] <= a["y"]
        )

    def assertNoOverlap(self, layout):
        boxes = list(layout["nodes"].values())
        for index, first in enumerate(boxes):
            self.assertGreaterEqual(first["x"], 0)
            self.assertGreaterEqual(first["y"], 0)
            self.assertLessEqual(first["x"] + first["w"], layout["width"])
            self.assertLessEqual(first["y"] + first["h"], layout["height"])
            for second in boxes[index + 1 :]:
                self.assertFalse(self.overlap(first, second))

    def test_two_units_deterministic(self):
        from .diagram import compute_layout

        first = compute_layout([1, 2], [(1, 2)], 1)
        self.assertEqual(first, compute_layout([1, 2], [(1, 2)], 1))
        self.assertEqual((first["nodes"][1]["layer"], first["nodes"][2]["layer"]), (0, 1))
        self.assertLess(first["nodes"][1]["x"], first["nodes"][2]["x"])
        self.assertEqual([edge["kind"] for edge in first["edges"]], ["forward"])
        self.assertNoOverlap(first)

    def test_cycle_and_bidirectional_edges_get_distinct_paths(self):
        from .diagram import compute_layout

        layout = compute_layout([1, 2, 3], [(1, 2), (2, 1), (2, 3), (3, 1)], 1)
        kinds = {(e["from"], e["to"]): e["kind"] for e in layout["edges"]}
        self.assertEqual(kinds, {(1, 2): "forward", (2, 1): "back", (2, 3): "forward", (3, 1): "back"})
        self.assertTrue(all(e["bidirectional"] for e in layout["edges"] if {e["from"], e["to"]} == {1, 2}))
        self.assertEqual(len({e["path"] for e in layout["edges"]}), 4)
        self.assertNoOverlap(layout)
        back = [e for e in layout["edges"] if e["kind"] == "back"]
        self.assertEqual(sorted(e["lane"] for e in back), [0, 1])

    def test_eight_units_branching_no_overlap_and_unreachable_last(self):
        from .diagram import compute_layout

        edges = [(1, 2), (2, 3), (2, 4), (2, 1), (3, 5), (4, 5), (5, 6), (6, 2), (1, 6), (7, 1)]
        layout = compute_layout(list(range(1, 9)), edges, 1)
        self.assertNoOverlap(layout)
        self.assertEqual(layout["nodes"][1]["layer"], 0)
        self.assertEqual(layout["nodes"][6]["layer"], 1)
        unreachable = {pk for pk, box in layout["nodes"].items() if box["unreachable"]}
        self.assertEqual(unreachable, {7, 8})
        self.assertEqual(layout["nodes"][7]["layer"], layout["nodes"][8]["layer"])
        self.assertGreater(layout["nodes"][7]["layer"], max(layout["nodes"][pk]["layer"] for pk in range(1, 7)))
        same = compute_layout([1, 2, 3], [(1, 2), (1, 3), (2, 3), (3, 2)], 1)
        self.assertEqual({e["kind"] for e in same["edges"] if {e["from"], e["to"]} == {2, 3}}, {"same"})
        self.assertNoOverlap(same)

    def test_forward_edges_always_advance_exactly_one_layer(self):
        from .diagram import compute_layout

        layout = compute_layout([1, 2, 3], [(1, 2), (2, 3), (1, 3)], 1)
        self.assertEqual(layout["nodes"][3]["layer"], 1)
        self.assertEqual({e["kind"] for e in layout["edges"]}, {"forward", "same"})
        self.assertNoOverlap(layout)

    def test_compact_is_smaller(self):
        from .diagram import compute_layout

        edges = [(1, 2), (2, 3)]
        self.assertLess(compute_layout([1, 2, 3], edges, 1, compact=True)["width"], compute_layout([1, 2, 3], edges, 1)["width"])

    @staticmethod
    def path_points(path, steps=40):
        """SVG yolunu (M, L, Q, C; mutlak) örnekleyip nokta listesi döndürür; ayrıca düz kesimleri verir."""
        import re

        tokens = re.findall(r"[MLQC]|-?\d+(?:\.\d+)?", path)
        points, segments, index, current = [], [], 0, None
        while index < len(tokens):
            command = tokens[index]
            index += 1
            count = {"M": 1, "L": 1, "Q": 2, "C": 3}[command]
            coords = [(float(tokens[index + 2 * i]), float(tokens[index + 2 * i + 1])) for i in range(count)]
            index += 2 * count
            if command == "M":
                current = coords[0]
                points.append(current)
                continue
            for step in range(1, steps + 1):
                t = step / steps
                chain = [current] + coords
                while len(chain) > 1:
                    chain = [((1 - t) * a[0] + t * b[0], (1 - t) * a[1] + t * b[1]) for a, b in zip(chain, chain[1:])]
                points.append(chain[0])
            if command == "L":
                segments.append((current, coords[0]))
            current = coords[-1]
        return points, segments

    def inside_any_box(self, layout, point, skip=()):
        x, y = point
        eps = 0.6
        for pk, box in layout["nodes"].items():
            if pk in skip:
                continue
            if box["x"] + eps < x < box["x"] + box["w"] - eps and box["y"] + eps < y < box["y"] + box["h"] - eps:
                return pk
        return None

    def test_same_layer_arcs_have_per_layer_lanes_and_clear_next_column(self):
        from .diagram import compute_layout

        for compact in (False, True):
            # 1 -> 2..6 (katman 1); 2..6 arasında 10 aynı-katman oku; 2 -> 7 (katman 2); 7 ile 8 arasında aynı-katman oku.
            edges = [(1, n) for n in range(2, 7)] + [(a, b) for a in range(2, 7) for b in range(a + 1, 7)]
            edges += [(2, 7), (2, 8), (7, 8), (8, 7)]
            layout = compute_layout(list(range(1, 9)), edges, 1, compact=compact)
            self.assertNoOverlap(layout)
            same = [e for e in layout["edges"] if e["kind"] == "same"]
            by_layer = {}
            for edge in same:
                by_layer.setdefault(layout["nodes"][edge["from"]]["layer"], []).append(edge["lane"])
            self.assertEqual(sorted(by_layer[1]), list(range(10)))
            self.assertEqual(sorted(by_layer[2]), [0, 1])  # şerit numarası katman başına sıfırlanır
            for edge in same:
                layer = layout["nodes"][edge["from"]]["layer"]
                nxt = [b["x"] for b in layout["nodes"].values() if b["layer"] == layer + 1]
                points, _ = self.path_points(edge["path"])
                limit = min(nxt) if nxt else layout["width"]
                self.assertLess(max(x for x, _ in points), limit)
                for point in points:
                    self.assertIsNone(self.inside_any_box(layout, point), edge)

    def test_back_edges_route_through_column_gaps_not_boxes(self):
        from .diagram import compute_layout

        # Her katmanda birkaç kutu; birden çok katman atlayan ve komşu geri dönüşler.
        edges = [(1, 2), (1, 3), (1, 4), (2, 5), (3, 5), (4, 6), (5, 7), (6, 7), (7, 8), (7, 9)]
        edges += [(5, 1), (6, 1), (7, 2), (8, 1), (9, 5), (7, 6), (8, 3)]
        for compact in (False, True):
            layout = compute_layout(list(range(1, 10)), edges, 1, compact=compact)
            self.assertNoOverlap(layout)
            back = [e for e in layout["edges"] if e["kind"] == "back"]
            self.assertGreaterEqual(len(back), 5)
            for edge in back:
                points, segments = self.path_points(edge["path"])
                for point in points:
                    self.assertIsNone(self.inside_any_box(layout, point), edge)
                # Düşey parçalar hiçbir kutunun x aralığına girmez (kutunun altından geçen şerit hariç).
                for (x1, y1), (x2, y2) in segments:
                    if abs(x1 - x2) < 0.01 and abs(y1 - y2) > 1:
                        for box in layout["nodes"].values():
                            self.assertFalse(box["x"] <= x1 <= box["x"] + box["w"], (edge, box))
                self.assertLessEqual(max(y for _, y in points), layout["height"])
                self.assertGreaterEqual(min(x for x, _ in points), 0)
            self.assertEqual(layout, compute_layout(list(range(1, 10)), edges, 1, compact=compact))


class FlowDiagramViewTests(FlowFixtureMixin, TestCase):
    def url(self):
        return reverse("flow_transitions", args=[self.flow.pk])

    def test_admin_sees_svg_without_inline_style_or_script(self):
        self.client.force_login(self.admin)
        response = self.client.get(self.url())
        html = response.content.decode()
        self.assertContains(response, '<svg class="flow-diagram"')
        self.assertContains(response, 'role="img"')
        self.assertContains(response, "marker-end=")
        self.assertNotIn("style=", html)
        self.assertNotRegex(html, r"<script(?![^>]*\bsrc=)")
        self.assertContains(response, "fd-start")
        self.assertContains(response, "fd-edge-back")
        self.assertIn("Başlangıç birimi: Öğrenci İşleri", response.context["diagram"]["description"])

    def test_flagging_unreachable_inactive_and_long_names(self):
        self.d.display_name = "Çok Uzun Bir Birim Adı Ki Kutuya Sığmaz Elbette"
        self.d.is_active = False
        self.d.save()
        self.flow.units.add(self.d)
        self.client.force_login(self.admin)
        response = self.client.get(self.url())
        node = [n for n in response.context["diagram"]["nodes"] if n["pk"] == self.d.pk][0]
        self.assertIn("fd-unreachable", node["css"])
        self.assertIn("fd-inactive", node["css"])
        self.assertTrue(node["label"].endswith("…"))
        self.assertLessEqual(len(node["label"]), 21)
        self.assertEqual(node["full"], self.d.display_name)
        self.assertContains(response, f"<title>{self.d.display_name} (Ulaşılamıyor, Pasif)</title>")

    def test_non_admin_and_anonymous_denied(self):
        self.client.force_login(self.plain)
        self.assertEqual(self.client.get(self.url()).status_code, 403)
        self.client.logout()
        self.assertRedirects(self.client.get(self.url()), f"/giris/?next={self.url()}")

    def test_query_count_constant(self):
        self.client.force_login(self.admin)
        self.client.get(self.url())
        with CaptureQueriesContext(connection) as small:
            self.client.get(self.url())
        for index in range(6):
            extra = make_unit(f"x{index}", f"Ek {index}")
            self.flow.units.add(extra)
            FlowTransition.objects.create(flow=self.flow, from_unit=self.c, to_unit=extra)
        with CaptureQueriesContext(connection) as large:
            self.client.get(self.url())
        self.assertEqual(len(small), len(large))


class SeedStudentFlowTests(TestCase):
    def test_third_flow_starts_with_student_and_rerun_keeps_it(self):
        call_command("seed_demo", "--password", "Deneme-Sifre-91", "--admin-password", "Yonetici-Sifre-17", stdout=io.StringIO())
        flow = Flow.objects.get(name="Öğrenci Belgesi Talebi")
        self.assertEqual(flow.start_unit.username, "ogrenci_1")
        self.assertEqual(flow.start_unit.kind, Unit.Kind.STUDENT)
        self.assertEqual(list(flow.unreachable_units()), [])
        self.assertEqual(list(flow.units_without_return_path()), [])
        count = FlowTransition.objects.filter(flow=flow).count()
        call_command("seed_demo", stdout=io.StringIO())
        self.assertEqual(Flow.objects.filter(name="Öğrenci Belgesi Talebi").count(), 1)
        self.assertEqual(FlowTransition.objects.filter(flow=flow).count(), count)
