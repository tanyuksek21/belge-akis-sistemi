import io

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse

from .models import Flow, FlowTransition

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
    def run_seed(self, *args):
        out = io.StringIO()
        call_command("seed_demo", *args, stdout=out)
        return out.getvalue()

    def test_seed_is_idempotent_and_builds_flows(self):
        first = self.run_seed()
        self.assertIn("Rastgele şifre", first)
        counts = (Unit.objects.count(), Flow.objects.count(), FlowTransition.objects.count())
        self.assertEqual(counts, (10, 2, 11))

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

    def test_password_argument_used_and_existing_untouched(self):
        existing = make_unit("ogrenci_1", "Eski Ad")
        old_hash = existing.password
        output = self.run_seed("--password", "Deneme-Sifre-91")
        self.assertNotIn("Rastgele", output)
        self.assertTrue(Unit.objects.get(username="yonetici").check_password("Deneme-Sifre-91"))
        existing.refresh_from_db()
        self.assertEqual(existing.password, old_hash)
        self.assertEqual(existing.display_name, "Eski Ad")
