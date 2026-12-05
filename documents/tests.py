import hashlib
import logging
import shutil
import tempfile
from datetime import datetime, timedelta
from datetime import timezone as dt_timezone
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.core import mail
from django.core.exceptions import ValidationError
from django.core.files.storage import default_storage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, connection
from django.http import HttpResponse
from django.test import Client, RequestFactory, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from django.utils.log import AdminEmailHandler

from accounts.forms import UnitUpdateForm
from core.middleware import RequestSizeLimitMiddleware

from flows.models import Flow, FlowTransition

from . import services
from .models import (
    Document,
    DocumentVersion,
    Movement,
    Notification,
    reference_validator,
    version_label,
)
from .durations import humanize_duration
from .storage import clean_original_name, download_name, safe_extension, stored_path

Unit = get_user_model()
PASSWORD = "x-Gizli-123"
STATE_CHANGING = ("document_sign", "document_forward", "document_return", "document_complete", "document_revise")


def make_unit(username, display_name="", **extra):
    return Unit.objects.create_user(
        username, password=f"{PASSWORD}-{username}", display_name=display_name, **extra
    )


def password_of(unit):
    return f"{PASSWORD}-{unit.username}"


def upload(content=b"icerik", name="form.pdf"):
    return SimpleUploadedFile(name, content, content_type="application/pdf")


def stored_files(root):
    return {path for path in Path(root).rglob("*") if path.is_file()}


class DocumentTestCase(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.media = tempfile.mkdtemp(prefix="belge-test-")
        cls.media_override = override_settings(MEDIA_ROOT=cls.media)
        cls.media_override.enable()

    @classmethod
    def tearDownClass(cls):
        cls.media_override.disable()
        shutil.rmtree(cls.media, ignore_errors=True)
        super().tearDownClass()

    @classmethod
    def setUpTestData(cls):
        cls.admin = make_unit("yonetici", "Yönetici", kind=Unit.Kind.ADMIN)
        cls.oi = make_unit("ogrenci_isleri", "Öğrenci İşleri")
        cls.sek = make_unit("sekreter", "Sekreter")
        cls.dan = make_unit("danisman", "Danışman")
        cls.bol = make_unit("bolum", "Bölüm Başkanı")
        cls.out = make_unit("disarida", "Dışarıdaki")
        cls.passive = make_unit("pasif", "Pasif Birim")
        cls.flow = Flow.objects.create(name="Diploma Başvuru Formu", start_unit=cls.oi)
        cls.flow.units.set([cls.oi, cls.sek, cls.dan, cls.bol, cls.passive])
        for src, dst in [
            (cls.oi, cls.sek),
            (cls.sek, cls.dan),
            (cls.sek, cls.oi),
            (cls.sek, cls.passive),
            (cls.dan, cls.bol),
            (cls.bol, cls.sek),
        ]:
            FlowTransition.objects.create(flow=cls.flow, from_unit=src, to_unit=dst)
        cls.passive.is_active = False
        cls.passive.save()

    def new_document(self, content=b"ilk", reference="20201234", name="form.pdf"):
        return services.create_document(self.oi, self.flow, reference, "", upload(content, name))

    def forward(self, document, src, dst, note=""):
        return services.forward_document(document, src, dst, note)

    def read_version(self, version):
        with default_storage.open(version.file.name, "rb") as handle:
            return handle.read()

    def login(self, unit):
        self.client.force_login(unit)


class VersionLabelTests(TestCase):
    def test_labels(self):
        self.assertEqual([version_label(n) for n in (0, 1, 2, 10)], ["A", "A1", "A2", "A10"])


class StorageHelperTests(TestCase):
    def test_original_name_is_sanitized(self):
        self.assertEqual(clean_original_name("..\\..\\x.php"), "x.php")
        self.assertEqual(clean_original_name("../../etc/passwd"), "passwd")
        self.assertEqual(clean_original_name(".."), "dosya")
        self.assertEqual(clean_original_name("a\x00b\n.pdf"), "ab.pdf")
        long = clean_original_name("a" * 400 + ".pdf")
        self.assertLessEqual(len(long), 255)
        self.assertTrue(long.endswith(".pdf"))

    def test_safe_extension(self):
        self.assertEqual(safe_extension("Form.PDF"), ".pdf")
        self.assertEqual(safe_extension("x.p hp"), "")
        self.assertEqual(safe_extension("noext"), "")
        self.assertEqual(safe_extension("a." + "b" * 40), "")
        self.assertEqual(safe_extension(".gitignore"), "")

    def test_download_name_transliterates(self):
        name = download_name("20201234", "Diploma Başvuru Formu", "A1", "x.pdf")
        self.assertEqual(name, "20201234_diploma-basvuru-formu_A1.pdf")
        self.assertEqual(download_name("1", "İĞÜŞÖÇ ığüşöç", "A", "x"), "1_igusoc-igusoc_A")


class CreateDocumentTests(DocumentTestCase):
    def test_create_makes_version_a_held_by_creator(self):
        document = self.new_document()
        self.assertEqual(document.current_unit, self.oi)
        self.assertEqual(document.status, Document.Status.ACTIVE)
        version = document.versions.get()
        self.assertEqual((version.label, version.action, version.created_by), ("A", "UPLOAD", self.oi))
        self.assertEqual(self.read_version(version), b"ilk")
        self.assertEqual(version.sha256, hashlib.sha256(b"ilk").hexdigest())
        self.assertEqual(version.size, 3)

    def test_only_start_unit_can_create(self):
        with self.assertRaises(services.DocumentError):
            services.create_document(self.sek, self.flow, "1", "", upload())
        self.assertFalse(Document.objects.exists())

    def test_inactive_flow_rejected(self):
        Flow.objects.filter(pk=self.flow.pk).update(is_active=False)
        with self.assertRaises(services.DocumentError):
            self.new_document()

    def test_invalid_reference_rejected(self):
        for reference in ["../x", "a b", "x" * 65, "", "   ", "a/b", "..", ".x", "ü1", "a\\b"]:
            with self.subTest(reference=reference), self.assertRaises(services.DocumentError):
                self.new_document(reference=reference)
        self.assertFalse(Document.objects.exists())

    def test_valid_reference_variants(self):
        for reference in ["20201234", "EVRAK-2024_001.a", "x" * 64]:
            self.assertEqual(self.new_document(reference=reference).reference, reference)

    def test_empty_and_oversized_files_rejected(self):
        with self.assertRaises(services.DocumentError):
            self.new_document(content=b"")
        with override_settings(MAX_UPLOAD_MB=1):
            with self.assertRaises(services.DocumentError):
                self.new_document(content=b"x" * (1024 * 1024 + 1))
            self.assertEqual(self.new_document(content=b"x" * 1024 * 1024).versions.count(), 1)

    def test_dangerous_original_name_does_not_affect_storage_path(self):
        document = self.new_document(name="..\\..\\x.php")
        version = document.versions.get()
        self.assertEqual(version.original_filename, "x.php")
        self.assertRegex(version.file.name, rf"^documents/{document.pk}/20201234_A_[0-9a-f]{{12}}\.php$")
        long_doc = self.new_document(name="é" * 500 + ".pdf", reference="uzun")
        long_version = long_doc.versions.get()
        self.assertLessEqual(len(long_version.original_filename), 255)
        self.assertRegex(long_version.file.name, rf"^documents/{long_doc.pk}/uzun_A_[0-9a-f]{{12}}\.pdf$")
        self.assertTrue(default_storage.exists(version.file.name))
        self.assertFalse(list(Path(self.media).glob("*.php")))

    def test_rule_failures_leave_no_files(self):
        document = self.new_document()
        before = stored_files(self.media)
        with self.assertRaises(services.DocumentError):
            services.add_revision(document, self.oi, upload(), "x" * 600)
        with self.assertRaises(services.DocumentError):
            services.add_revision(document, self.sek, upload())
        self.assertEqual(before, stored_files(self.media))

    def test_no_orphan_file_when_database_fails_after_file_is_written(self):
        document = self.new_document()
        before = stored_files(self.media)

        def failing_save(*args, **kwargs):
            self.assertEqual(len(stored_files(self.media) - before), 1)
            raise IntegrityError("kayıt başarısız")

        with mock.patch.object(DocumentVersion, "save", side_effect=failing_save):
            with self.assertRaises(IntegrityError):
                services.add_revision(document, self.oi, upload(b"yeni"))
        self.assertEqual(before, stored_files(self.media))
        self.assertEqual(document.versions.count(), 1)


class StoredNameTests(DocumentTestCase):
    def test_stored_name_contains_reference_label_and_random_part(self):
        document = self.new_document(reference="20201234")
        services.add_revision(document, self.oi, upload(b"v1", "Düzeltme.PDF"))
        names = [v.file.name for v in document.versions.order_by("number")]
        self.assertRegex(names[0], rf"^documents/{document.pk}/20201234_A_[0-9a-f]{{12}}\.pdf$")
        self.assertRegex(names[1], rf"^documents/{document.pk}/20201234_A1_[0-9a-f]{{12}}\.pdf$")
        self.assertNotEqual(names[0], names[1])

    def test_stored_path_is_defensive(self):
        for reference in ["../../etc/passwd", "a/b\\c", "x" * 500, "a..b", "..", "", None, "é ü"]:
            path = stored_path(7, reference, "A12", "x.pdf")
            with self.subTest(reference=reference):
                self.assertRegex(path, r"^documents/7/[A-Za-z0-9._-]+$")
                self.assertNotIn("..", path)
                self.assertLessEqual(len(path), 255)
        self.assertLessEqual(len(stored_path(10**18, "x" * 64, "A" * 40, "x." + "b" * 10)), 255)

    def test_download_name_is_unchanged(self):
        document = self.new_document(reference="EV-1", name="x.pdf")
        self.login(self.oi)
        response = self.client.get(reverse("document_download", args=[document.pk]))
        self.assertIn("EV-1_diploma-basvuru-formu_A.pdf", response["Content-Disposition"])
        list(response.streaming_content)

    def test_reference_pattern_rejects_trailing_newline(self):
        with self.assertRaises(ValidationError):
            reference_validator("123\n")
        reference_validator("123")


class RevisionAndSignTests(DocumentTestCase):
    def test_labels_and_old_files_survive(self):
        document = self.new_document(b"v0")
        services.add_revision(document, self.oi, upload(b"v1", "b.pdf"), "düzeltme")
        services.sign_document(document, self.oi, password_of(self.oi), upload(b"v2", "c.pdf"))
        versions = list(document.versions.order_by("number"))
        self.assertEqual([v.label for v in versions], ["A", "A1", "A2"])
        self.assertEqual([v.action for v in versions], ["UPLOAD", "REVISION", "SIGN"])
        self.assertEqual([self.read_version(v) for v in versions], [b"v0", b"v1", b"v2"])
        self.assertEqual(len({v.file.name for v in versions}), 3)
        self.assertEqual(versions[1].note, "düzeltme")

    def test_wrong_password_rejected_no_version(self):
        document = self.new_document()
        before = stored_files(self.media)
        for password in ["yanlis", "", password_of(self.sek)]:
            with self.assertRaises(services.DocumentError):
                services.sign_document(document, self.oi, password, upload(b"imza"))
        self.assertEqual(document.versions.count(), 1)
        self.assertEqual(before, stored_files(self.media))

    def test_signing_without_file_copies_latest(self):
        document = self.new_document(b"orijinal", name="Form.PDF")
        signed = services.sign_document(document, self.oi, password_of(self.oi), note="imza")
        first = document.versions.get(number=0)
        self.assertEqual(signed.label, "A1")
        self.assertNotEqual(signed.file.name, first.file.name)
        self.assertEqual(signed.sha256, first.sha256)
        self.assertEqual(self.read_version(signed), b"orijinal")
        self.assertEqual(self.read_version(first), b"orijinal")
        self.assertEqual(signed.original_filename, "Form.PDF")
        self.assertTrue(signed.file.name.endswith(".pdf"))

    def test_signing_with_file_uses_new_content(self):
        document = self.new_document(b"orijinal")
        signed = services.sign_document(document, self.oi, password_of(self.oi), upload(b"imzali"))
        self.assertEqual(self.read_version(signed), b"imzali")
        self.assertEqual(signed.sha256, hashlib.sha256(b"imzali").hexdigest())

    def test_non_holder_cannot_do_anything(self):
        document = self.new_document()
        self.forward(document, self.oi, self.sek)
        count = DocumentVersion.objects.count()
        attempts = [
            lambda: services.add_revision(document, self.oi, upload()),
            lambda: services.sign_document(document, self.oi, password_of(self.oi)),
            lambda: services.forward_document(document, self.oi, self.sek),
            lambda: services.return_document(document, self.oi, "neden"),
            lambda: services.complete_document(document, self.oi),
            lambda: services.add_revision(document, self.out, upload()),
        ]
        for attempt in attempts:
            with self.assertRaises(services.DocumentError):
                attempt()
        self.assertEqual(DocumentVersion.objects.count(), count)
        self.assertEqual(Movement.objects.count(), 1)

    def test_versions_are_append_only(self):
        document = self.new_document()
        version = document.versions.get()
        with self.assertRaises(ValueError):
            version.delete()
        version.note = "x"
        with self.assertRaises(ValueError):
            version.save()


class ForwardTests(DocumentTestCase):
    def test_forward_moves_document_and_notifies(self):
        document = self.new_document()
        services.add_revision(document, self.oi, upload(b"v1"))
        self.forward(document, self.oi, self.sek, "bakınız")
        document.refresh_from_db()
        self.assertEqual(document.current_unit, self.sek)
        movement = Movement.objects.get()
        self.assertEqual((movement.from_unit, movement.to_unit, movement.kind), (self.oi, self.sek, "FORWARD"))
        self.assertEqual(movement.version.label, "A1")
        self.assertEqual(movement.note, "bakınız")
        notice = Notification.objects.get()
        self.assertEqual((notice.recipient, notice.document, notice.is_read), (self.sek, document, False))

    def test_target_outside_flow_options_rejected(self):
        document = self.new_document()
        for target in (self.dan, self.bol, self.out, self.oi):
            with self.assertRaises(services.DocumentError):
                self.forward(document, self.oi, target)
        document.refresh_from_db()
        self.assertEqual(document.current_unit, self.oi)
        self.assertFalse(Movement.objects.exists() or Notification.objects.exists())

    def test_inactive_target_rejected(self):
        document = self.new_document()
        self.forward(document, self.oi, self.sek)
        with self.assertRaises(services.DocumentError):
            self.forward(document, self.sek, self.passive)

    def test_forward_targets_exclude_inactive(self):
        document = self.new_document()
        self.assertEqual(list(services.forward_targets(document, self.sek)), [self.dan, self.oi])


class ReturnTests(DocumentTestCase):
    def test_return_goes_to_last_sender_with_notification(self):
        document = self.new_document()
        self.forward(document, self.oi, self.sek)
        self.forward(document, self.sek, self.dan)
        services.return_document(document, self.dan, "yanlış birim")
        document.refresh_from_db()
        self.assertEqual(document.current_unit, self.sek)
        movement = Movement.objects.order_by("id").last()
        self.assertEqual((movement.kind, movement.from_unit, movement.to_unit), ("RETURN", self.dan, self.sek))
        self.assertEqual(movement.note, "yanlış birim")
        notice = Notification.objects.order_by("id").last()
        self.assertEqual(notice.recipient, self.sek)
        self.assertIn("yanlış birim", notice.message)

    def test_return_ignores_flow_options(self):
        document = self.new_document()
        self.forward(document, self.oi, self.sek)
        FlowTransition.objects.filter(from_unit=self.sek, to_unit=self.oi).delete()
        FlowTransition.objects.filter(from_unit=self.oi).delete()
        services.return_document(document, self.sek, "iade")
        document.refresh_from_db()
        self.assertEqual(document.current_unit, self.oi)

    def test_note_required(self):
        document = self.new_document()
        self.forward(document, self.oi, self.sek)
        for note in ("", "   "):
            with self.assertRaises(services.DocumentError):
                services.return_document(document, self.sek, note)
        document.refresh_from_db()
        self.assertEqual(document.current_unit, self.sek)

    def test_never_forwarded_document_cannot_be_returned(self):
        document = self.new_document()
        with self.assertRaises(services.DocumentError):
            services.return_document(document, self.oi, "neden")

    def test_no_ping_pong_after_return(self):
        document = self.new_document()
        self.forward(document, self.oi, self.sek)
        services.return_document(document, self.sek, "iade")
        self.assertIsNone(services.return_target(document, self.oi))
        with self.assertRaises(services.DocumentError):
            services.return_document(document, self.oi, "tekrar")
        self.forward(document, self.oi, self.sek)
        self.assertEqual(services.return_target(document, self.sek), self.oi)

    def test_return_to_inactive_sender_rejected(self):
        document = self.new_document()
        self.forward(document, self.oi, self.sek)
        Unit.objects.filter(pk=self.oi.pk).update(is_active=False)
        with self.assertRaises(services.DocumentError):
            services.return_document(document, self.sek, "iade")


class CompleteTests(DocumentTestCase):
    def test_conditions(self):
        document = self.new_document()
        with self.assertRaises(services.DocumentError):
            services.complete_document(document, self.oi)
        self.forward(document, self.oi, self.sek)
        with self.assertRaises(services.DocumentError):
            services.complete_document(document, self.sek)
        self.forward(document, self.sek, self.dan)
        self.forward(document, self.dan, self.bol)
        self.forward(document, self.bol, self.sek)
        self.forward(document, self.sek, self.oi)
        self.assertTrue(services.can_complete(document, self.oi))
        services.complete_document(document, self.oi)
        document.refresh_from_db()
        self.assertEqual(document.status, Document.Status.COMPLETED)
        self.assertIsNotNone(document.completed_at)

    def test_completed_document_rejects_everything(self):
        document = self.new_document()
        self.forward(document, self.oi, self.sek)
        self.forward(document, self.sek, self.oi)
        services.complete_document(document, self.oi)
        versions = DocumentVersion.objects.count()
        movements = Movement.objects.count()
        attempts = [
            lambda: services.add_revision(document, self.oi, upload()),
            lambda: services.sign_document(document, self.oi, password_of(self.oi)),
            lambda: services.forward_document(document, self.oi, self.sek),
            lambda: services.return_document(document, self.oi, "x"),
            lambda: services.complete_document(document, self.oi),
        ]
        for attempt in attempts:
            with self.assertRaises(services.DocumentError):
                attempt()
        self.assertEqual((DocumentVersion.objects.count(), Movement.objects.count()), (versions, movements))


class FullFlowTests(DocumentTestCase):
    def post(self, name, document, data=None):
        return self.client.post(reverse(name, args=[document.pk]), data or {})

    def assert_state(self, document, holder, versions, movements, notifications):
        document.refresh_from_db()
        self.assertEqual(document.current_unit, holder)
        self.assertEqual(document.versions.count(), versions)
        self.assertEqual(document.movements.count(), movements)
        self.assertEqual(Notification.objects.filter(document=document).count(), notifications)

    def test_diploma_application_flow(self):
        self.login(self.oi)
        response = self.client.post(
            reverse("document_create"),
            {"flow": self.flow.pk, "reference": "20201234", "title": "Başvuru", "file": upload(b"basvuru")},
        )
        document = Document.objects.get()
        self.assertRedirects(response, reverse("document_detail", args=[document.pk]))
        self.assert_state(document, self.oi, 1, 0, 0)

        self.post("document_forward", document, {"target": self.sek.pk, "note": "kontrol"})
        self.assert_state(document, self.sek, 1, 1, 1)

        self.login(self.sek)
        self.post("document_forward", document, {"target": self.dan.pk})
        self.assert_state(document, self.dan, 1, 2, 2)

        self.login(self.dan)
        response = self.post("document_sign", document, {"password": "yanlis"})
        self.assertRedirects(response, reverse("document_detail", args=[document.pk]))
        self.assert_state(document, self.dan, 1, 2, 2)
        self.post("document_sign", document, {"password": password_of(self.dan), "note": "uygundur"})
        self.assert_state(document, self.dan, 2, 2, 2)
        self.post("document_forward", document, {"target": self.bol.pk})
        self.assert_state(document, self.bol, 2, 3, 3)

        self.login(self.bol)
        self.post("document_sign", document, {"password": password_of(self.bol), "file": upload(b"onayli")})
        self.assert_state(document, self.bol, 3, 3, 3)
        self.post("document_forward", document, {"target": self.sek.pk})
        self.assert_state(document, self.sek, 3, 4, 4)

        self.login(self.sek)
        self.post("document_forward", document, {"target": self.oi.pk})
        self.assert_state(document, self.oi, 3, 5, 5)

        self.login(self.oi)
        response = self.client.get(reverse("document_download", args=[document.pk]))
        self.assertEqual(b"".join(response.streaming_content), b"onayli")
        self.assertIn("20201234_diploma-basvuru-formu_A2.pdf", response["Content-Disposition"])
        self.post("document_complete", document)
        document.refresh_from_db()
        self.assertEqual(document.status, Document.Status.COMPLETED)
        self.assertEqual(
            [(m.from_unit.username, m.to_unit.username) for m in document.movements.order_by("id")],
            [
                ("ogrenci_isleri", "sekreter"),
                ("sekreter", "danisman"),
                ("danisman", "bolum"),
                ("bolum", "sekreter"),
                ("sekreter", "ogrenci_isleri"),
            ],
        )
        response = self.client.get(reverse("document_detail", args=[document.pk]))
        self.assertContains(response, "Tamamlandı")
        self.assertContains(response, "A2")
        self.assertEqual(
            [v.created_by.username for v in document.versions.order_by("number")],
            ["ogrenci_isleri", "danisman", "bolum"],
        )


class PermissionTests(DocumentTestCase):
    def setUp(self):
        self.document = self.new_document(b"v0")
        services.add_revision(self.document, self.oi, upload(b"v1"))
        self.forward(self.document, self.oi, self.sek)
        self.forward(self.document, self.sek, self.dan)
        self.latest_url = reverse("document_download", args=[self.document.pk])
        self.old_url = reverse("document_version_download", args=[self.document.pk, 0])
        self.detail_url = reverse("document_detail", args=[self.document.pk])

    def test_anonymous_redirected_to_login(self):
        urls = (
            self.latest_url,
            self.old_url,
            self.detail_url,
            reverse("document_sent"),
            reverse("document_create"),
            reverse("document_all"),
        )
        for url in urls:
            response = self.client.get(url)
            self.assertEqual(response.status_code, 302)
            self.assertTrue(response.url.startswith(reverse("login")))

    def test_unrelated_unit_gets_404(self):
        self.login(self.out)
        for url in (self.latest_url, self.old_url, self.detail_url):
            self.assertEqual(self.client.get(url).status_code, 404)
        for name in STATE_CHANGING:
            self.assertEqual(self.client.post(reverse(name, args=[self.document.pk])).status_code, 404)

    def test_holder_downloads_latest_but_not_old_versions(self):
        self.login(self.dan)
        response = self.client.get(self.latest_url)
        self.assertEqual(b"".join(response.streaming_content), b"v1")
        self.assertEqual(self.client.get(self.old_url).status_code, 403)
        page = self.client.get(self.detail_url)
        self.assertNotContains(page, "Hareketler")
        self.assertNotContains(page, self.old_url)

    def test_past_unit_sees_in_sent_list_but_cannot_download(self):
        self.login(self.sek)
        listing = self.client.get(reverse("document_sent"))
        self.assertContains(listing, "20201234")
        self.assertContains(listing, "Danışman")
        self.assertEqual(self.client.get(self.latest_url).status_code, 403)
        self.assertEqual(self.client.get(self.old_url).status_code, 403)
        page = self.client.get(self.detail_url)
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, "Son versiyonu indir")
        self.assertNotContains(page, "İmzala")

    def test_admin_and_creator_download_old_versions(self):
        for unit in (self.admin, self.oi):
            self.login(unit)
            response = self.client.get(self.old_url)
            self.assertEqual(b"".join(response.streaming_content), b"v0")
            self.assertIn("_A.pdf", response["Content-Disposition"])
            self.assertContains(self.client.get(self.detail_url), "Hareketler")
        self.login(self.admin)
        self.assertEqual(self.client.get(self.latest_url).status_code, 403)

    def test_download_headers(self):
        self.login(self.dan)
        response = self.client.get(self.latest_url)
        self.assertEqual(response["Content-Type"], "application/octet-stream")
        self.assertEqual(response["X-Content-Type-Options"], "nosniff")
        self.assertEqual(
            response["Content-Disposition"],
            'attachment; filename="20201234_diploma-basvuru-formu_A1.pdf"',
        )
        list(response.streaming_content)

    def test_dangerous_name_download_is_safe(self):
        document = self.new_document(reference="evrak-2", name="..\\..\\x.php")
        self.login(self.oi)
        response = self.client.get(reverse("document_download", args=[document.pk]))
        self.assertEqual(
            response["Content-Disposition"], 'attachment; filename="evrak-2_diploma-basvuru-formu_A.php"'
        )
        self.assertEqual(response["Content-Type"], "application/octet-stream")
        list(response.streaming_content)

    def test_media_url_does_not_serve_files(self):
        version = self.document.versions.first()
        self.login(self.admin)
        for prefix in ("/media/", "/static/", "/"):
            self.assertEqual(self.client.get(prefix + version.file.name).status_code, 404)

    def test_unit_without_start_flow_cannot_create(self):
        self.login(self.sek)
        self.assertEqual(self.client.get(reverse("document_create")).status_code, 403)
        response = self.client.post(
            reverse("document_create"), {"flow": self.flow.pk, "reference": "9", "file": upload()}
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(Document.objects.count(), 1)
        self.assertNotContains(self.client.get(reverse("inbox")), "Yeni Belge")
        self.login(self.oi)
        self.assertContains(self.client.get(reverse("inbox")), "Yeni Belge")

    def test_documents_all_is_admin_only(self):
        self.login(self.oi)
        self.assertEqual(self.client.get(reverse("document_all")).status_code, 403)
        self.login(self.admin)
        self.assertEqual(self.client.get(reverse("document_all")).status_code, 200)

    def test_state_changing_views_reject_get(self):
        self.login(self.dan)
        for name in STATE_CHANGING:
            self.assertEqual(self.client.get(reverse(name, args=[self.document.pk])).status_code, 405)


class InputViewTests(DocumentTestCase):
    def create(self, **data):
        self.login(self.oi)
        payload = {"flow": self.flow.pk, "reference": "123", "file": upload(), **data}
        return self.client.post(reverse("document_create"), payload)

    def test_invalid_reference_rejected_by_form(self):
        for reference in ["../x", "a b", "x" * 65]:
            response = self.create(reference=reference)
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.context["form"].errors)
        self.assertFalse(Document.objects.exists())

    def test_empty_and_oversized_files_rejected_by_form(self):
        self.assertEqual(self.create(file=upload(b"")).status_code, 200)
        self.assertFalse(Document.objects.exists())
        with override_settings(MAX_UPLOAD_MB=1):
            response = self.create(file=upload(b"x" * (1024 * 1024 + 1)))
            self.assertEqual(response.status_code, 200)
            self.assertContains(response, "en fazla 1 MB")
        self.assertFalse(Document.objects.exists())

    def test_other_units_flow_is_not_selectable(self):
        other = Flow.objects.create(name="Başka", start_unit=self.sek)
        response = self.create(flow=other.pk)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Document.objects.exists())

    def test_wrong_password_shows_error_message(self):
        document = self.new_document()
        self.login(self.oi)
        response = self.client.post(
            reverse("document_sign", args=[document.pk]), {"password": "yanlis"}, follow=True
        )
        self.assertContains(response, "Şifre hatalı")
        self.assertEqual(document.versions.count(), 1)

    def test_sign_form_hides_password(self):
        document = self.new_document()
        self.login(self.oi)
        page = self.client.get(reverse("document_detail", args=[document.pk]))
        self.assertContains(page, 'type="password"')
        self.assertContains(page, 'autocomplete="current-password"')

    def test_forward_form_lists_only_allowed_active_targets(self):
        document = self.new_document()
        self.forward(document, self.oi, self.sek)
        self.login(self.sek)
        page = self.client.get(reverse("document_detail", args=[document.pk]))
        self.assertContains(page, "Danışman")
        self.assertContains(page, "Öğrenci İşleri")
        self.assertNotContains(page, "Pasif Birim")
        self.assertNotContains(page, "Bölüm Başkanı")

    def test_no_options_message(self):
        document = self.new_document()
        self.forward(document, self.oi, self.sek)
        FlowTransition.objects.filter(from_unit=self.sek).delete()
        self.login(self.sek)
        page = self.client.get(reverse("document_detail", args=[document.pk]))
        self.assertContains(page, "gönderebileceğiniz bir birim tanımlı değil")


class NotificationTests(DocumentTestCase):
    def test_notifications_for_forward_and_return(self):
        document = self.new_document()
        self.forward(document, self.oi, self.sek)
        services.return_document(document, self.sek, "yanlış")
        recipients = Notification.objects.order_by("id").values_list("recipient__username", flat=True)
        self.assertEqual(list(recipients), ["sekreter", "ogrenci_isleri"])

    def test_mark_read_only_own(self):
        document = self.new_document()
        self.forward(document, self.oi, self.sek)
        notice = Notification.objects.get()
        url = reverse("notification_read", args=[notice.pk])
        self.login(self.oi)
        self.assertEqual(self.client.post(url).status_code, 404)
        notice.refresh_from_db()
        self.assertFalse(notice.is_read)
        self.login(self.sek)
        self.assertEqual(self.client.get(url).status_code, 405)
        self.assertRedirects(self.client.post(url), reverse("inbox"))
        notice.refresh_from_db()
        self.assertTrue(notice.is_read)

    def test_mark_all_read_only_own(self):
        document = self.new_document()
        self.forward(document, self.oi, self.sek)
        services.return_document(document, self.sek, "iade")
        self.login(self.sek)
        self.client.post(reverse("notification_read_all"))
        self.assertEqual(Notification.objects.filter(recipient=self.sek, is_read=False).count(), 0)
        self.assertEqual(Notification.objects.filter(recipient=self.oi, is_read=False).count(), 1)

    def test_inbox_lists_documents_notifications_and_badge(self):
        document = self.new_document(reference="EV-7")
        services.add_revision(document, self.oi, upload(b"v1"))
        self.forward(document, self.oi, self.sek)
        self.login(self.sek)
        page = self.client.get(reverse("inbox"))
        self.assertContains(page, "EV-7")
        self.assertContains(page, "Öğrenci İşleri")
        self.assertContains(page, "A1")
        self.assertContains(page, "birimi tarafından size gönderildi")
        self.assertContains(page, 'class="nav-badge"')
        self.assertEqual(page.context["unread_notification_count"], 1)
        self.client.post(reverse("notification_read_all"))
        page = self.client.get(reverse("inbox"))
        self.assertNotContains(page, 'class="nav-badge"')
        self.assertContains(page, "EV-7")
        self.login(self.oi)
        self.assertContains(self.client.get(reverse("inbox")), "Bekleyen belge yok")

    def test_inbox_query_count_does_not_grow(self):
        counts = []
        for batch in range(2):
            for i in range(4):
                document = self.new_document(reference=f"N{batch}{i}")
                self.forward(document, self.oi, self.sek)
            self.login(self.sek)
            with self.assertNumQueries(6) as context:
                self.client.get(reverse("inbox"))
            counts.append(len(context.captured_queries))
        self.assertEqual(counts[0], counts[1])


class ListTests(DocumentTestCase):
    def test_all_documents_filters_and_pagination(self):
        other = Flow.objects.create(name="Muafiyet", start_unit=self.oi)
        other.units.set([self.oi, self.sek])
        for i in range(27):
            self.new_document(reference=f"D{i:02d}")
        services.create_document(self.oi, other, "MUAF-1", "", upload())
        done = Document.objects.get(reference="D00")
        self.forward(done, self.oi, self.sek)
        self.forward(done, self.sek, self.oi)
        services.complete_document(done, self.oi)
        self.login(self.admin)
        url = reverse("document_all")
        self.assertEqual(len(self.client.get(url).context["page"]), 25)
        self.assertEqual(len(self.client.get(url, {"page": 2}).context["page"]), 3)
        self.assertEqual([d.reference for d in self.client.get(url, {"q": "muaf"}).context["page"]], ["MUAF-1"])
        completed = self.client.get(url, {"durum": "COMPLETED"}).context["page"]
        self.assertEqual([d.reference for d in completed], ["D00"])
        self.assertEqual(len(self.client.get(url, {"akis": other.pk}).context["page"]), 1)
        self.assertEqual(len(self.client.get(url, {"durum": "x", "akis": "x"}).context["page"]), 25)

    def test_all_documents_query_count_is_constant(self):
        self.login(self.admin)
        url = reverse("document_all")
        self.new_document(reference="Q1")
        with self.assertNumQueries(7) as context:
            self.client.get(url)
        first = len(context.captured_queries)
        for i in range(10):
            self.new_document(reference=f"Q{i + 2}")
        with self.assertNumQueries(first):
            self.client.get(url)

    def test_sent_list_scope_and_query_count(self):
        self.new_document(reference="M1")
        passing = self.new_document(reference="P1")
        self.forward(passing, self.oi, self.sek)
        self.forward(self.new_document(reference="X1"), self.oi, self.sek)
        self.login(self.dan)
        self.assertEqual(len(self.client.get(reverse("document_sent")).context["page"]), 0)
        self.login(self.sek)
        refs = {d.reference for d in self.client.get(reverse("document_sent")).context["page"]}
        self.assertEqual(refs, {"P1", "X1"})
        self.login(self.oi)
        with self.assertNumQueries(5):
            response = self.client.get(reverse("document_sent"))
        self.assertEqual({d.reference for d in response.context["page"]}, {"M1", "P1", "X1"})


class FlowDeletionTests(DocumentTestCase):
    def test_flow_with_documents_cannot_be_deleted(self):
        self.new_document()
        self.login(self.admin)
        page = self.client.get(reverse("flow_delete", args=[self.flow.pk]))
        self.assertContains(page, "belge bulunduğu için")
        self.client.post(reverse("flow_delete", args=[self.flow.pk]))
        self.assertTrue(Flow.objects.filter(pk=self.flow.pk).exists())

    def test_flow_without_documents_can_be_deleted(self):
        empty = Flow.objects.create(name="Boş", start_unit=self.oi)
        self.login(self.admin)
        self.client.post(reverse("flow_delete", args=[empty.pk]))
        self.assertFalse(Flow.objects.filter(pk=empty.pk).exists())


class AdminTests(DocumentTestCase):
    def test_admin_is_read_only(self):
        document = self.new_document()
        superuser = Unit.objects.create_superuser("super", password=PASSWORD)
        self.login(superuser)
        for model in ("document", "documentversion", "movement", "notification"):
            self.assertEqual(self.client.get(reverse(f"admin:documents_{model}_changelist")).status_code, 200)
            self.assertEqual(self.client.get(reverse(f"admin:documents_{model}_add")).status_code, 403)
        version = document.versions.get()
        page = self.client.get(reverse("admin:documents_documentversion_change", args=[version.pk]))
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, "/media/")
        response = self.client.post(
            reverse("admin:documents_documentversion_delete", args=[version.pk]), {"post": "yes"}
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(DocumentVersion.objects.count(), 1)


class ReturnRuleTests(DocumentTestCase):
    def test_unit_that_received_by_return_cannot_return_again(self):
        document = self.new_document()
        self.forward(document, self.oi, self.sek)
        self.forward(document, self.sek, self.dan)
        services.return_document(document, self.dan, "eksik")
        self.assertIsNone(services.return_target(document, self.sek))
        with self.assertRaises(services.DocumentError):
            services.return_document(document, self.sek, "tekrar")
        document.refresh_from_db()
        self.assertEqual(document.current_unit, self.sek)
        self.assertEqual(document.movements.count(), 3)

    def test_chain_of_returns_cannot_be_built(self):
        document = self.new_document()
        self.forward(document, self.oi, self.sek)
        self.forward(document, self.sek, self.dan)
        services.return_document(document, self.dan, "bir")
        for unit in (self.sek, self.oi, self.dan, self.bol):
            self.assertIsNone(services.return_target(document, unit))
        self.forward(document, self.sek, self.dan)
        self.assertEqual(services.return_target(document, self.dan), self.sek)

    def test_return_over_http_end_to_end(self):
        self.login(self.oi)
        self.client.post(
            reverse("document_create"),
            {"flow": self.flow.pk, "reference": "R-1", "file": upload(b"icerik")},
        )
        document = Document.objects.get()
        self.client.post(reverse("document_forward", args=[document.pk]), {"target": self.sek.pk})
        self.login(self.sek)
        self.client.post(reverse("document_forward", args=[document.pk]), {"target": self.dan.pk})
        self.login(self.dan)
        page = self.client.get(reverse("document_detail", args=[document.pk]))
        self.assertContains(page, "Belge size Sekreter tarafından gönderildi")
        response = self.client.post(
            reverse("document_return", args=[document.pk]), {"note": "imza eksik"}, follow=True
        )
        self.assertContains(response, "Sekreter birimine iade edildi")
        document.refresh_from_db()
        self.assertEqual(document.current_unit, self.sek)
        self.login(self.sek)
        page = self.client.get(reverse("document_detail", args=[document.pk]))
        self.assertNotContains(page, reverse("document_return", args=[document.pk]))
        response = self.client.post(
            reverse("document_return", args=[document.pk]), {"note": "tekrar"}, follow=True
        )
        self.assertContains(response, "iade edilemez")
        document.refresh_from_db()
        self.assertEqual(document.current_unit, self.sek)
        self.login(self.oi)
        inbox = self.client.get(reverse("inbox"))
        self.assertNotContains(inbox, "imza eksik")

    def test_return_not_possible_after_reassignment(self):
        document = self.new_document()
        self.forward(document, self.oi, self.sek)
        services.reassign_document(document, self.admin, self.dan, "taşındı")
        self.assertIsNone(services.return_target(document, self.dan))
        with self.assertRaises(services.DocumentError):
            services.return_document(document, self.dan, "iade")


class NotificationLengthTests(DocumentTestCase):
    def test_longest_inputs_produce_valid_notifications(self):
        Unit.objects.filter(pk=self.sek.pk).update(display_name="Ş" * 150)
        sek = Unit.objects.get(pk=self.sek.pk)
        document = self.new_document(reference="9" * 64)
        services.forward_document(document, self.oi, sek, "n" * 500)
        returned = services.return_document(document, sek, "ğ" * 500)
        self.assertEqual(returned.current_unit, self.oi)
        services.forward_document(document, self.oi, sek, "n" * 500)
        services.reassign_document(document, self.admin, self.dan, "a" * 500)
        for notice in Notification.objects.all():
            notice.full_clean()
            self.assertLessEqual(len(notice.message), 700)
        self.assertEqual(Notification.objects.count(), 4)
        self.assertIn("…", Notification.objects.filter(recipient=self.oi).get().message)

    def test_forward_notification_includes_short_note(self):
        document = self.new_document()
        self.forward(document, self.oi, self.sek, "lütfen acil bakın")
        self.assertIn("Not: lütfen acil bakın", Notification.objects.get().message)
        other = self.new_document(reference="2")
        self.forward(other, self.oi, self.sek)
        self.assertNotIn("Not:", Notification.objects.filter(document=other).get().message)


class SensitiveDataTests(DocumentTestCase):
    def test_error_report_hides_signing_password(self):
        document = self.new_document()
        self.login(self.oi)
        self.client.raise_request_exception = False
        secret = password_of(self.oi)
        logger = logging.getLogger("django.request")
        handler = AdminEmailHandler(include_html=True)
        logger.addHandler(handler)
        try:
            with (
                override_settings(ADMINS=[("Yönetici", "yonetici@example.com")]),
                mock.patch.object(logger, "propagate", False),
                mock.patch.object(services, "_create_version", side_effect=RuntimeError("beklenmeyen")),
            ):
                response = self.client.post(
                    reverse("document_sign", args=[document.pk]), {"password": secret}
                )
        finally:
            logger.removeHandler(handler)
        self.assertEqual(response.status_code, 500)
        self.assertEqual(len(mail.outbox), 1)
        report = mail.outbox[0].body + "".join(content for content, _ in mail.outbox[0].alternatives)
        self.assertIn("RuntimeError", report)
        self.assertNotIn(secret, report)


class SignAttemptLimitTests(DocumentTestCase):
    def sign(self, document, password):
        return self.client.post(reverse("document_sign", args=[document.pk]), {"password": password})

    def test_wrong_password_is_a_distinct_error_type(self):
        self.assertTrue(issubclass(services.WrongPassword, services.DocumentError))
        document = self.new_document()
        with self.assertRaises(services.WrongPassword):
            services.sign_document(document, self.oi, "yanlis")

    def test_password_is_checked_before_the_document_is_locked(self):
        document = self.new_document()
        with mock.patch.object(services, "_lock", side_effect=AssertionError("kilit alındı")):
            with self.assertRaises(services.WrongPassword):
                services.sign_document(document, self.oi, "yanlis")

    def test_authorization_is_rechecked_under_the_lock(self):
        document = self.new_document()
        self.forward(document, self.oi, self.sek)
        with self.assertRaises(services.DocumentError) as raised:
            services.sign_document(document, self.oi, password_of(self.oi))
        self.assertNotIsInstance(raised.exception, services.WrongPassword)
        self.assertEqual(document.versions.count(), 1)

    def test_fifth_wrong_password_logs_out(self):
        document = self.new_document()
        self.login(self.oi)
        for _ in range(4):
            self.assertRedirects(self.sign(document, "yanlis"), reverse("document_detail", args=[document.pk]))
        self.assertEqual(self.client.get(reverse("inbox")).status_code, 200)
        response = self.sign(document, "yanlis")
        self.assertRedirects(response, reverse("login"), fetch_redirect_response=False)
        follow = self.client.get(reverse("login"))
        self.assertContains(follow, "çok sayıda yanlış imza şifresi")
        self.assertEqual(self.client.get(reverse("inbox")).status_code, 302)
        self.assertEqual(document.versions.count(), 1)

    def test_success_resets_the_counter(self):
        document = self.new_document()
        self.login(self.oi)
        for _ in range(4):
            self.sign(document, "yanlis")
        self.sign(document, password_of(self.oi))
        self.assertEqual(document.versions.count(), 2)
        for _ in range(4):
            self.sign(document, "yanlis")
        self.assertEqual(self.client.get(reverse("inbox")).status_code, 200)

    def test_limit_is_configurable(self):
        document = self.new_document()
        self.login(self.oi)
        with override_settings(SIGN_MAX_FAILURES=2):
            self.sign(document, "yanlis")
            self.assertRedirects(self.sign(document, "yanlis"), reverse("login"))

    @override_settings(SIGN_MAX_FAILURES=3)
    def test_counter_is_per_unit_not_per_session(self):
        document = self.new_document()
        clients = [Client() for _ in range(3)]
        for client in clients:
            client.force_login(self.oi)
        url = reverse("document_sign", args=[document.pk])
        for client in clients[:2]:
            client.post(url, {"password": "yanlis"})
        self.assertEqual(Unit.objects.get(pk=self.oi.pk).password_failures, 2)
        self.assertRedirects(clients[2].post(url, {"password": "yanlis"}), reverse("login"))
        self.assertEqual(Unit.objects.get(pk=self.oi.pk).password_failures, 0)
        self.assertEqual(document.versions.count(), 1)

    def test_remaining_attempts_are_shown(self):
        document = self.new_document()
        self.login(self.oi)
        response = self.client.post(
            reverse("document_sign", args=[document.pk]), {"password": "yanlis"}, follow=True
        )
        self.assertContains(response, "Kalan deneme hakkı: 4")


class ReassignTests(DocumentTestCase):
    def test_admin_reassigns_and_records_actor(self):
        document = self.new_document()
        self.forward(document, self.oi, self.sek)
        services.reassign_document(document, self.admin, self.bol, "danışman yok")
        document.refresh_from_db()
        self.assertEqual(document.current_unit, self.bol)
        movement = Movement.objects.order_by("id").last()
        self.assertEqual(
            (movement.kind, movement.from_unit, movement.to_unit, movement.actor, movement.note),
            ("REASSIGN", self.sek, self.bol, self.admin, "danışman yok"),
        )
        notice = Notification.objects.order_by("id").last()
        self.assertEqual(notice.recipient, self.bol)
        self.assertIn("yönetici tarafından size aktarıldı", notice.message)
        self.assertIn("danışman yok", notice.message)

    def test_actor_is_recorded_for_forward_and_return(self):
        document = self.new_document()
        self.forward(document, self.oi, self.sek)
        services.return_document(document, self.sek, "iade")
        self.assertEqual([m.actor for m in document.movements.order_by("id")], [self.oi, self.sek])

    def test_rules(self):
        document = self.new_document()
        cases = [
            (self.oi, self.sek, "not"),
            (self.admin, self.sek, ""),
            (self.admin, self.passive, "not"),
            (self.admin, self.oi, "not"),
            (self.admin, self.out, "not"),
        ]
        for actor, target, note in cases:
            with self.subTest(actor=actor.username, target=target.username, note=note):
                with self.assertRaises(services.DocumentError):
                    services.reassign_document(document, actor, target, note)
        document.refresh_from_db()
        self.assertEqual(document.current_unit, self.oi)
        self.assertFalse(Movement.objects.exists() or Notification.objects.exists())

    def test_ignores_flow_transitions_and_completed_documents_are_rejected(self):
        document = self.new_document()
        services.reassign_document(document, self.admin, self.bol, "doğrudan")
        self.assertFalse(self.flow.can_send(self.oi, self.bol))
        self.forward(document, self.bol, self.sek)
        self.forward(document, self.sek, self.oi)
        services.complete_document(document, self.oi)
        with self.assertRaises(services.DocumentError):
            services.reassign_document(document, self.admin, self.dan, "geç")

    def test_over_http_admin_only_and_section_visibility(self):
        document = self.new_document()
        url = reverse("document_reassign", args=[document.pk])
        detail = reverse("document_detail", args=[document.pk])
        self.login(self.oi)
        self.assertNotContains(self.client.get(detail), "Belgeyi başka birime aktar")
        self.assertEqual(self.client.post(url, {"target": self.dan.pk, "note": "x"}).status_code, 403)
        self.login(self.admin)
        page = self.client.get(detail)
        self.assertContains(page, "Belgeyi başka birime aktar")
        options = str(page.context["reassign_form"]["target"])  # aktarma <select> öğesi
        self.assertIn(f'value="{self.dan.pk}"', options)  # aktif katılımcı seçenekte olmalı
        self.assertIn(f'value="{self.bol.pk}"', options)
        self.assertNotIn(f'value="{self.passive.pk}"', options)  # pasif birim sunulmaz
        targets = page.context["reassign_form"].fields["target"].queryset
        self.assertIn(self.dan, targets)
        self.assertNotIn(self.passive, targets)
        self.assertEqual(self.client.get(url).status_code, 405)
        response = self.client.post(url, {"target": self.dan.pk, "note": "yönlendirme"})
        self.assertRedirects(response, detail)
        document.refresh_from_db()
        self.assertEqual(document.current_unit, self.dan)
        page = self.client.get(detail)
        self.assertContains(page, "Yönetici aktarımı")
        self.assertContains(page, "aktaran yönetici: Yönetici")
        response = self.client.post(url, {"target": self.passive.pk, "note": "x"}, follow=True)
        document.refresh_from_db()
        self.assertEqual(document.current_unit, self.dan)

    def test_reassign_with_deleted_actor_gives_message_not_integrity_error(self):
        document = self.new_document()
        self.forward(document, self.oi, self.sek)
        Unit.objects.filter(pk=self.admin.pk).delete()
        with self.assertRaisesMessage(services.DocumentError, "Yönetici hesabı bulunamadı"):
            services.reassign_document(document, self.admin, self.bol, "x")
        document.refresh_from_db()
        self.assertEqual(document.current_unit, self.sek)
        self.assertFalse(Movement.objects.filter(kind="REASSIGN").exists())

    def test_reassign_to_deleted_target_gives_message(self):
        document = self.new_document()
        self.forward(document, self.oi, self.sek)
        target = self.bol
        with mock.patch.object(services, "reassign_targets") as targets:
            targets.return_value.filter.return_value.first.return_value = target
            Unit.objects.filter(pk=target.pk).delete()
            with self.assertRaisesMessage(services.DocumentError, "Belge seçilen birime aktarılamaz"):
                services.reassign_document(document, self.admin, target, "x")
        self.assertFalse(Movement.objects.filter(kind="REASSIGN").exists())

    def test_anonymous_redirected(self):
        document = self.new_document()
        response = self.client.post(reverse("document_reassign", args=[document.pk]))
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.url.startswith(reverse("login")))


class DeactivationGuardTests(DocumentTestCase):
    def form(self, unit, editor=None):
        return UnitUpdateForm(
            {"display_name": unit.display_name, "kind": unit.kind},
            instance=Unit.objects.get(pk=unit.pk),
            editor=editor or self.admin,
        )

    def test_unit_holding_an_active_document_cannot_be_deactivated(self):
        document = self.new_document()
        self.forward(document, self.oi, self.sek)
        form = self.form(self.sek)
        self.assertFalse(form.is_valid())
        self.assertIn("Bu birimde bekleyen 1 belge var", form.errors["is_active"][0])
        self.assertIn("önce belgeleri gönderin ya da aktarın", form.errors["is_active"][0])
        self.client.force_login(self.admin)
        self.client.post(
            reverse("unit_update", args=[self.sek.pk]), {"display_name": "Sekreter", "kind": "UNIT"}
        )
        self.assertTrue(Unit.objects.get(pk=self.sek.pk).is_active)

    def test_allowed_once_the_document_moves_on_or_completes(self):
        document = self.new_document()
        self.forward(document, self.oi, self.sek)
        self.forward(document, self.sek, self.oi)
        self.assertTrue(self.form(self.sek).is_valid())
        self.assertFalse(self.form(self.oi).is_valid())
        services.complete_document(document, self.oi)
        self.assertTrue(self.form(self.oi).is_valid())

    def test_other_edits_still_work_while_active(self):
        document = self.new_document()
        self.forward(document, self.oi, self.sek)
        form = UnitUpdateForm(
            {"display_name": "Yeni Ad", "kind": "UNIT", "is_active": "on"},
            instance=Unit.objects.get(pk=self.sek.pk),
            editor=self.admin,
        )
        self.assertTrue(form.is_valid())

    def test_django_admin_form_is_guarded_too(self):
        document = self.new_document()
        self.forward(document, self.oi, self.sek)
        admin_form = admin.site._registry[Unit].form
        blocked = admin_form({"username": "sekreter"}, instance=Unit.objects.get(pk=self.sek.pk))
        blocked.is_valid()
        self.assertIn("Bu birimde bekleyen 1 belge var", blocked.errors["is_active"][0])
        free = admin_form({"username": "bolum"}, instance=Unit.objects.get(pk=self.bol.pk))
        free.is_valid()
        self.assertNotIn("is_active", free.errors)


class InboxArrivalKindTests(DocumentTestCase):
    def inbox_queries(self):
        self.client.force_login(self.sek)
        with CaptureQueriesContext(connection) as queries:
            self.client.get(reverse("inbox"))
        return len(queries)

    def test_arrival_kind_labels(self):
        forwarded = self.new_document(reference="F1")
        self.forward(forwarded, self.oi, self.sek)
        returned = self.new_document(reference="R1")
        self.forward(returned, self.oi, self.sek)
        self.forward(returned, self.sek, self.dan)
        services.return_document(returned, self.dan, "eksik")
        reassigned = self.new_document(reference="A1")
        self.forward(reassigned, self.oi, self.sek)
        self.forward(reassigned, self.sek, self.dan)
        services.reassign_document(reassigned, self.admin, self.sek, "devir")
        self.client.force_login(self.sek)
        response = self.client.get(reverse("inbox"))
        html = response.content.decode()
        row = lambda ref: html.split(f">{ref}</a>")[1].split("</tr>")[0]
        self.assertNotIn("badge", row("F1"))
        self.assertIn("iade", row("R1"))
        self.assertIn("yönetici aktarımı: Yönetici", row("A1"))
        self.assertIn("Danışman", row("A1"))

    def test_query_count_does_not_grow_with_documents(self):
        first = self.new_document(reference="D0")
        self.forward(first, self.oi, self.sek)
        one = self.inbox_queries()
        for i in range(1, 4):
            document = self.new_document(reference=f"D{i}")
            self.forward(document, self.oi, self.sek)
            self.forward(document, self.sek, self.dan)
            services.reassign_document(document, self.admin, self.sek, "devir")
        self.assertEqual(one, self.inbox_queries())


class DeactivationByCreatorTests(DocumentTestCase):
    def test_creator_with_circulating_document_cannot_be_deactivated(self):
        document = self.new_document()
        self.forward(document, self.oi, self.sek)
        form = UnitUpdateForm(
            {"display_name": "Öğrenci İşleri", "kind": "UNIT"},
            instance=Unit.objects.get(pk=self.oi.pk),
            editor=self.admin,
        )
        self.assertFalse(form.is_valid())
        message = form.errors["is_active"][0]
        self.assertIn("bekleyen 0 belge", message)
        self.assertIn("başlattığı ve dolaşımda olan 1 belge", message)
        services.reassign_document(document, self.admin, self.oi, "geri")
        services.complete_document(document, self.oi)
        form = UnitUpdateForm(
            {"display_name": "Öğrenci İşleri", "kind": "UNIT"},
            instance=Unit.objects.get(pk=self.oi.pk),
            editor=self.admin,
        )
        self.assertTrue(form.is_valid())


class DeactivationRaceTests(DocumentTestCase):
    def test_save_rechecks_after_a_forward_slips_in(self):
        form = UnitUpdateForm(
            {"display_name": "Sekreter", "kind": "UNIT"},
            instance=Unit.objects.get(pk=self.sek.pk),
            editor=self.admin,
        )
        self.assertTrue(form.is_valid())
        document = self.new_document()
        self.forward(document, self.oi, self.sek)
        self.assertFalse(form.save_keeping_an_admin())
        self.assertIn("Bu birimde bekleyen 1 belge var", form.errors["is_active"][0])
        self.assertTrue(Unit.objects.get(pk=self.sek.pk).is_active)

    def test_admin_form_rechecks_under_lock(self):
        admin_form = admin.site._registry[Unit].form
        form = admin_form(
            {"username": "sekreter", "date_joined": "2024-01-01 00:00:00", "kind": "UNIT"},
            instance=Unit.objects.get(pk=self.sek.pk),
        )
        with mock.patch("accounts.forms.deactivation_blocker", side_effect=[None, "engel"]):
            form.is_valid()
        self.assertIn("engel", " ".join(form.non_field_errors()))

    def test_targets_are_checked_for_activity_under_lock(self):
        document = self.new_document()
        stale = Unit.objects.filter(pk=self.sek.pk)
        Unit.objects.filter(pk=self.sek.pk).update(is_active=False)
        with mock.patch.object(services, "forward_targets", return_value=stale):
            with self.assertRaises(services.DocumentError):
                self.forward(document, self.oi, self.sek)
        document.refresh_from_db()
        self.assertEqual(document.current_unit, self.oi)
        Unit.objects.filter(pk=self.sek.pk).update(is_active=True)
        self.forward(document, self.oi, self.sek)
        Unit.objects.filter(pk=self.bol.pk).update(is_active=False)
        with mock.patch.object(services, "reassign_targets", return_value=Unit.objects.filter(pk=self.bol.pk)):
            with self.assertRaises(services.DocumentError):
                services.reassign_document(document, self.admin, self.bol, "not")
        document.refresh_from_db()
        self.assertEqual(document.current_unit, self.sek)


class CompleteByCreatorTests(DocumentTestCase):
    def test_creator_can_complete_after_flow_start_unit_changes(self):
        document = self.new_document()
        self.forward(document, self.oi, self.sek)
        self.forward(document, self.sek, self.oi)
        Flow.objects.filter(pk=self.flow.pk).update(start_unit=self.bol)
        document = Document.objects.get(pk=document.pk)
        self.assertTrue(services.can_complete(document, self.oi))
        services.complete_document(document, self.oi)
        document.refresh_from_db()
        self.assertEqual(document.status, Document.Status.COMPLETED)

    def test_new_start_unit_cannot_complete_others_documents(self):
        document = self.new_document()
        self.forward(document, self.oi, self.sek)
        Flow.objects.filter(pk=self.flow.pk).update(start_unit=self.sek)
        document = Document.objects.get(pk=document.pk)
        self.assertFalse(services.can_complete(document, self.sek))
        with self.assertRaises(services.DocumentError):
            services.complete_document(document, self.sek)


class NoteVisibilityTests(DocumentTestCase):
    def setUp(self):
        self.document = self.new_document()
        self.detail = reverse("document_detail", args=[self.document.pk])

    def test_holder_sees_last_movement_and_version_details(self):
        services.add_revision(self.document, self.oi, upload(b"v1"), "versiyon notu")
        self.forward(self.document, self.oi, self.sek, "acele bakınız")
        self.login(self.sek)
        page = self.client.get(self.detail)
        self.assertContains(page, "Son hareket")
        self.assertContains(page, "Öğrenci İşleri")
        self.assertContains(page, "Gönderim")
        self.assertContains(page, "acele bakınız")
        self.assertContains(page, "versiyon notu")
        self.assertContains(page, "Yeni dosya yüklendi")
        self.assertNotContains(page, "Hareketler")
        self.assertNotContains(page, "Versiyonlar")

    def test_return_and_reassign_are_labelled(self):
        self.forward(self.document, self.oi, self.sek)
        services.return_document(self.document, self.sek, "eksik evrak")
        self.login(self.oi)
        page = self.client.get(self.detail)
        self.assertContains(page, "İade")
        self.assertContains(page, "eksik evrak")
        services.reassign_document(self.document, self.admin, self.dan, "yönetici notu")
        self.login(self.dan)
        page = self.client.get(self.detail)
        self.assertContains(page, "Yönetici aktarımı")
        self.assertContains(page, "yönetici notu")

    def test_non_holder_does_not_see_last_movement_box(self):
        self.forward(self.document, self.oi, self.sek, "gizli not")
        self.login(self.oi)
        page = self.client.get(self.detail)
        self.assertNotContains(page, "Son hareket")
        self.assertContains(page, "Hareketler")
        self.login(self.admin)
        self.assertNotContains(self.client.get(self.detail), "Son hareket")

    def test_file_access_text_depends_on_role(self):
        self.forward(self.document, self.oi, self.sek)
        self.forward(self.document, self.sek, self.dan)
        self.login(self.sek)
        self.assertContains(self.client.get(self.detail), "dosyaya yalnızca belgeyi elinde tutan birim erişebilir")
        for unit in (self.admin, self.oi):
            self.login(unit)
            page = self.client.get(self.detail)
            self.assertNotContains(page, "dosyaya yalnızca belgeyi elinde tutan birim erişebilir")
            self.assertContains(page, "tüm versiyonları aşağıdaki listeden indirebilirsiniz")


class RequestSizeLimitTests(DocumentTestCase):
    def test_oversized_declared_length_is_rejected_before_reading_the_body(self):
        factory = RequestFactory()
        request = factory.post("/", data=b"", content_type="application/octet-stream")
        request.META["CONTENT_LENGTH"] = str(10 * 1024**3)
        request._stream = mock.Mock(read=mock.Mock(side_effect=AssertionError("gövde okundu")))
        middleware = RequestSizeLimitMiddleware(lambda request: HttpResponse("tamam"))
        response = middleware(request)
        self.assertEqual(response.status_code, 413)
        self.assertIn("text/plain", response["Content-Type"])
        self.assertIn("çok büyük", response.content.decode())

    def test_limit_is_upload_limit_plus_one_megabyte(self):
        middleware = RequestSizeLimitMiddleware(lambda request: HttpResponse("tamam"))
        request = RequestFactory().get("/")
        with override_settings(MAX_UPLOAD_MB=1):
            request.META["CONTENT_LENGTH"] = str(2 * 1024 * 1024)
            self.assertEqual(middleware(request).status_code, 200)
            request.META["CONTENT_LENGTH"] = str(2 * 1024 * 1024 + 1)
            self.assertEqual(middleware(request).status_code, 413)

    def test_anonymous_and_logged_in_requests_get_413(self):
        huge = {"CONTENT_LENGTH": str((settings.MAX_UPLOAD_MB + 2) * 1024 * 1024)}
        for url in (reverse("login"), reverse("document_create"), "/"):
            response = self.client.post(url, b"x", content_type="multipart/form-data; boundary=x", **huge)
            self.assertEqual(response.status_code, 413, url)
        self.login(self.oi)
        response = self.client.post(
            reverse("document_create"), b"x", content_type="multipart/form-data; boundary=x", **huge
        )
        self.assertEqual(response.status_code, 413)
        self.assertFalse(Document.objects.exists())

    def test_invalid_content_length_gets_400(self):
        for value in ("abc", "-5", "1.5", "²"):
            response = self.client.post(reverse("login"), b"x", content_type="text/plain", CONTENT_LENGTH=value)
            self.assertEqual(response.status_code, 400, value)

    def test_normal_requests_are_not_affected(self):
        self.login(self.oi)
        self.assertEqual(self.client.get("/").status_code, 200)
        response = self.client.post(
            reverse("document_create"), {"flow": self.flow.pk, "reference": "OK-1", "file": upload()}
        )
        self.assertEqual(response.status_code, 302)


class QueryParameterTests(DocumentTestCase):
    def test_non_ascii_digits_and_huge_numbers_do_not_break_the_filter(self):
        self.new_document()
        self.login(self.admin)
        for value in ("²", "٣", "9" * 30, "9" * 5000, "-1", "1e3"):
            response = self.client.get(reverse("document_all"), {"akis": value})
            self.assertEqual(response.status_code, 200, value[:10])
            self.assertEqual(len(response.context["page"]), 1)
        response = self.client.get(reverse("document_all"), {"akis": self.flow.pk})
        self.assertEqual(len(response.context["page"]), 1)


class InboxNotificationLimitTests(DocumentTestCase):
    def test_only_newest_fifty_are_listed_but_total_is_shown(self):
        document = self.new_document()
        Notification.objects.bulk_create(
            Notification(recipient=self.sek, document=document, message=f"bildirim {i:03d}") for i in range(60)
        )
        self.login(self.sek)
        response = self.client.get(reverse("inbox"))
        self.assertEqual(len(response.context["notifications"]), 50)
        self.assertEqual(response.context["unread_notification_count"], 60)
        self.assertContains(response, "60 okunmamış bildirimden en yeni 50 tanesi")
        self.assertContains(response, "bildirim 059")
        self.assertNotContains(response, "bildirim 000")


def waiting_since(document):
    return Document.objects.with_waiting_since().get(pk=document.pk).waiting_since


def set_age(document, **delta):
    """Belgenin oluşturulma ve tüm hareket zamanlarını (append-only kayıtlara dokunmadan) geriye alır."""
    moment = timezone.now() - timedelta(**delta)
    Document.objects.filter(pk=document.pk).update(created_at=moment)
    last = document.movements.order_by("-id").first()
    if last:
        Movement.objects.filter(pk=last.pk).update(created_at=moment)
    return moment


class HumanizeDurationTests(TestCase):
    def test_formats(self):
        self.assertEqual(humanize_duration(timedelta(seconds=30)), "1 dakikadan az")
        self.assertEqual(humanize_duration(timedelta(minutes=5)), "5 dakika")
        self.assertEqual(humanize_duration(timedelta(hours=5, minutes=10)), "5 saat 10 dakika")
        self.assertEqual(humanize_duration(timedelta(days=2, hours=3, minutes=9)), "2 gün 3 saat")
        self.assertEqual(humanize_duration(timedelta(days=2)), "2 gün")
        self.assertEqual(humanize_duration(timedelta(days=2, minutes=4)), "2 gün 4 dakika")


class WaitingStartTests(DocumentTestCase):
    def test_start_is_creation_time_without_movements(self):
        document = self.new_document()
        self.assertEqual(waiting_since(document), document.created_at)
        services.add_revision(document, self.oi, upload(b"v1"))
        services.sign_document(document, self.oi, password_of(self.oi))
        self.assertEqual(waiting_since(document), document.created_at)

    def test_start_follows_every_movement_kind(self):
        document = self.new_document()
        self.forward(document, self.oi, self.sek)
        first = document.movements.latest("id")
        self.assertEqual(waiting_since(document), first.created_at)
        services.add_revision(document, self.sek, upload(b"v1"))
        self.assertEqual(waiting_since(document), first.created_at)
        self.forward(document, self.sek, self.dan)
        second = document.movements.latest("id")
        self.assertEqual(waiting_since(document), second.created_at)
        services.return_document(document, self.dan, "eksik")
        third = document.movements.latest("id")
        self.assertEqual(waiting_since(document), third.created_at)
        services.reassign_document(document, self.admin, self.bol, "devir")
        fourth = document.movements.latest("id")
        self.assertEqual(waiting_since(document), fourth.created_at)

    def test_start_uses_movement_not_updated_at(self):
        document = self.new_document()
        self.forward(document, self.oi, self.sek)
        moved = document.movements.latest("id").created_at
        services.add_revision(document, self.sek, upload(b"v1"))
        self.assertGreater(Document.objects.get(pk=document.pk).updated_at, moved)
        self.assertEqual(waiting_since(document), moved)

    def test_waiting_properties_ignore_completed_documents(self):
        document = self.new_document()
        self.forward(document, self.oi, self.sek)
        self.forward(document, self.sek, self.oi)
        services.complete_document(document, self.oi)
        set_age(document, days=30)
        loaded = Document.objects.with_waiting_since().get(pk=document.pk)
        self.assertIsNone(loaded.waiting_delta)
        self.assertFalse(loaded.is_overdue)
        self.assertEqual(loaded.waiting_text, "")


@override_settings(OVERDUE_DAYS=3)
class OverdueTests(DocumentTestCase):
    def inbox(self, unit):
        self.login(unit)
        return self.client.get(reverse("inbox"))

    def test_threshold_both_sides_in_inbox_and_detail(self):
        document = self.new_document(reference="GEC-1")
        self.forward(document, self.oi, self.sek)
        set_age(document, days=2, hours=23)
        page = self.inbox(self.sek)
        self.assertContains(page, "2 gündür bekliyor")
        self.assertNotContains(page, "Gecikmiş")
        set_age(document, days=3, hours=1)
        page = self.inbox(self.sek)
        self.assertContains(page, "3 gündür bekliyor")
        self.assertContains(page, "Gecikmiş")
        detail = self.client.get(reverse("document_detail", args=[document.pk]))
        self.assertContains(detail, "3 gün 1 saat")
        self.assertContains(detail, "Gecikmiş")

    def test_threshold_follows_setting(self):
        document = self.new_document(reference="GEC-2")
        self.forward(document, self.oi, self.sek)
        set_age(document, days=4)
        with override_settings(OVERDUE_DAYS=5):
            self.assertNotContains(self.inbox(self.sek), "Gecikmiş")
        with override_settings(OVERDUE_DAYS=2):
            self.assertContains(self.inbox(self.sek), "Gecikmiş")

    def test_fresh_document_text(self):
        document = self.new_document(reference="YENI")
        self.forward(document, self.oi, self.sek)
        self.assertContains(self.inbox(self.sek), "1 günden kısa süredir bekliyor")

    def test_creator_waiting_without_movement_counts_from_creation(self):
        document = self.new_document(reference="KEND")
        set_age(document, days=5)
        self.assertContains(self.inbox(self.oi), "Gecikmiş")

    def test_completed_document_has_no_badge_or_waiting(self):
        document = self.new_document(reference="BITTI")
        self.forward(document, self.oi, self.sek)
        self.forward(document, self.sek, self.oi)
        services.complete_document(document, self.oi)
        set_age(document, days=30)
        self.login(self.admin)
        page = self.client.get(reverse("document_all"))
        self.assertContains(page, "BITTI")
        self.assertNotContains(page, "Gecikmiş")
        self.assertEqual(len(self.client.get(reverse("document_all"), {"geciken": "1"}).context["page"]), 0)
        detail = self.client.get(reverse("document_detail", args=[document.pk]))
        self.assertNotContains(detail, "Gecikmiş")
        self.assertNotContains(detail, "<dt>Bekleme</dt>")

    def test_overdue_filter_with_search_and_pagination(self):
        late = []
        for i in range(5):
            document = self.new_document(reference=f"LATE-{i}")
            self.forward(document, self.oi, self.sek)
            set_age(document, days=10)
            late.append(document)
        fresh = self.new_document(reference="FRESH-1")
        self.forward(fresh, self.oi, self.sek)
        other = self.new_document(reference="OTHER-1")
        self.forward(other, self.oi, self.sek)
        set_age(other, days=10)
        self.login(self.admin)
        with mock.patch("documents.views.DOCUMENTS_PER_PAGE", 2):
            first = self.client.get(reverse("document_all"), {"geciken": "1", "q": "LATE"})
            self.assertEqual(first.context["page"].paginator.count, 5)
            self.assertEqual(len(first.context["page"]), 2)
            self.assertContains(first, "geciken=1")
            self.assertContains(first, "page=2")
            self.assertNotContains(first, "FRESH-1")
            last = self.client.get(reverse("document_all"), {"geciken": "1", "q": "LATE", "page": 3})
            self.assertEqual(len(last.context["page"]), 1)
            everything = self.client.get(reverse("document_all"), {"geciken": "1"})
            self.assertEqual(everything.context["page"].paginator.count, 6)
            unfiltered = self.client.get(reverse("document_all"))
            self.assertEqual(unfiltered.context["page"].paginator.count, 7)
        self.assertContains(self.client.get(reverse("document_all"), {"geciken": "1"}), "checked")

    def test_waiting_not_shown_to_touched_non_holder(self):
        document = self.new_document(reference="GIZ")
        self.forward(document, self.oi, self.sek)
        self.forward(document, self.sek, self.dan)
        set_age(document, days=9)
        self.login(self.sek)
        page = self.client.get(reverse("document_detail", args=[document.pk]))
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, "Gecikmiş")
        self.assertNotContains(page, "<dt>Bekleme</dt>")

    def test_all_documents_non_admin_forbidden_for_filter(self):
        self.login(self.sek)
        self.assertEqual(self.client.get(reverse("document_all"), {"geciken": "1"}).status_code, 403)

    def test_list_query_counts_do_not_grow(self):
        def counts():
            result = []
            for unit, name in ((self.sek, "inbox"), (self.admin, "document_all")):
                self.login(unit)
                with CaptureQueriesContext(connection) as queries:
                    self.client.get(reverse(name))
                result.append(len(queries))
            return result

        first = self.new_document(reference="Q0")
        self.forward(first, self.oi, self.sek)
        before = counts()
        for i in range(1, 5):
            document = self.new_document(reference=f"Q{i}")
            self.forward(document, self.oi, self.sek)
            set_age(document, days=i + 3)
        self.assertEqual(before, counts())


class TimelineTests(DocumentTestCase):
    def build(self):
        document = self.new_document(reference="ZC-1")
        services.add_revision(document, self.oi, upload(b"v1"), "ek sayfa")
        services.sign_document(document, self.oi, password_of(self.oi), note="imza notu")
        self.forward(document, self.oi, self.sek, "sekretere not")
        self.forward(document, self.sek, self.dan, "danışmana not")
        services.return_document(document, self.dan, "eksik evrak")
        services.reassign_document(document, self.admin, self.bol, "yönetici notu")
        return Document.objects.get(pk=document.pk)

    def stamp(self, document, offsets):
        """offsets: önce versiyonlar (numara sırası), sonra hareketler (id sırası) için gün cinsinden zamanlar."""
        base = timezone.now() - timedelta(days=30)
        versions = list(document.versions.order_by("number"))
        moves = list(document.movements.order_by("id"))
        for obj, model, offset in zip(versions + moves, [DocumentVersion] * len(versions) + [Movement] * len(moves), offsets):
            model.objects.filter(pk=obj.pk).update(created_at=base + offset)
        return base

    def test_order_and_content(self):
        document = self.build()
        base = self.stamp(
            document,
            [
                timedelta(0),
                timedelta(hours=1),
                timedelta(hours=2),
                timedelta(hours=2),  # imza ile gönderim aynı anda
                timedelta(days=2, hours=5),
                timedelta(days=3),
                timedelta(days=4),
            ],
        )
        versions = list(document.versions.select_related("created_by").order_by("-number"))
        moves = list(document.movements.select_related("from_unit", "to_unit", "version", "actor").order_by("id"))
        now = base + timedelta(days=6)
        timeline = services.build_timeline(document, versions, moves, now=now)
        self.assertEqual(
            [event["kind"] for event in timeline],
            ["UPLOAD", "REVISION", "SIGN", "FORWARD", "FORWARD", "RETURN", "REASSIGN"],
        )
        upload_event, revision, sign, forward, forward2, back, reassign = timeline
        self.assertEqual(upload_event["version"], "A")
        self.assertEqual((revision["version"], revision["note"], revision["version_number"]), ("A1", "ek sayfa", 1))
        self.assertEqual((sign["version"], sign["note"], sign["actor"]), ("A2", "imza notu", self.oi))
        self.assertEqual((forward["from_unit"], forward["to_unit"], forward["note"]), (self.oi, self.sek, "sekretere not"))
        self.assertEqual(reassign["actor"], self.admin)
        self.assertEqual(reassign["stay"], "2 gün")
        self.assertTrue(reassign["stay_open"])
        self.assertEqual(upload_event["stay"], "2 saat")
        self.assertEqual(upload_event["stay_unit"], self.oi)
        self.assertEqual(forward["stay"], "2 gün 3 saat")
        self.assertEqual(forward["stay_unit"], self.sek)
        self.assertFalse(forward["stay_open"])
        self.assertEqual(back["stay"], "1 gün")

    def test_same_instant_orders_version_before_movement(self):
        document = self.build()
        self.stamp(document, [timedelta(0)] * 7)
        versions = list(document.versions.select_related("created_by"))
        moves = list(document.movements.select_related("from_unit", "to_unit", "version", "actor").order_by("id"))
        first = services.build_timeline(document, versions, moves)
        second = services.build_timeline(document, list(reversed(versions)), moves)
        self.assertEqual([e["kind"] for e in first], [e["kind"] for e in second])
        self.assertEqual([e["kind"] for e in first][:4], ["UPLOAD", "REVISION", "SIGN", "FORWARD"])

    def test_completion_closes_last_stay(self):
        document = self.new_document(reference="ZC-2")
        self.forward(document, self.oi, self.sek)
        self.forward(document, self.sek, self.oi)
        services.complete_document(document, self.oi)
        document = Document.objects.get(pk=document.pk)
        versions = list(document.versions.select_related("created_by"))
        moves = list(document.movements.select_related("from_unit", "to_unit", "version", "actor").order_by("id"))
        timeline = services.build_timeline(document, versions, moves, now=timezone.now() + timedelta(days=50))
        self.assertEqual(timeline[-1]["kind"], "COMPLETE")
        self.assertFalse(timeline[-2]["stay_open"])
        self.assertEqual(timeline[-2]["stay"], "1 dakikadan az")

    def test_page_shows_timeline_to_history_viewers_with_download_links(self):
        document = self.build()
        url = reverse("document_detail", args=[document.pk])
        for unit in (self.admin, self.oi):
            self.login(unit)
            page = self.client.get(url)
            self.assertContains(page, "zaman çizelgesi")
            for text in ("ek sayfa", "imza notu", "sekretere not", "eksik evrak", "yönetici notu",
                         "aktaran yönetici: Yönetici", "Belge açıldı", "Yönetici aktarımı", "(şu an burada)"):
                self.assertContains(page, text)
            self.assertContains(page, reverse("document_version_download", args=[document.pk, 1]))
            self.assertEqual(self.client.get(reverse("document_version_download", args=[document.pk, 1])).status_code, 200)

    def test_unauthorised_units_do_not_get_timeline_or_old_notes(self):
        document = self.build()
        url = reverse("document_detail", args=[document.pk])
        self.login(self.bol)  # elinde tutan
        page = self.client.get(url)
        self.assertContains(page, "Son hareket")
        self.assertContains(page, "yönetici notu")
        for hidden in ("zaman çizelgesi", "sekretere not", "danışmana not", "eksik evrak", "ek sayfa",
                       "dosyasını indir"):
            self.assertNotContains(page, hidden)
        self.login(self.sek)  # dokunmuş ama elinde değil
        page = self.client.get(url)
        for hidden in ("zaman çizelgesi", "Son hareket", "sekretere not", "danışmana not", "dosyasını indir"):
            self.assertNotContains(page, hidden)
        self.login(self.out)
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_query_count_does_not_grow_with_events(self):
        document = self.new_document(reference="ZC-3")
        self.login(self.admin)
        url = reverse("document_detail", args=[document.pk])

        def count():
            with CaptureQueriesContext(connection) as queries:
                self.assertEqual(self.client.get(url).status_code, 200)
            return len(queries)

        few = count()
        for i in range(4):
            services.add_revision(document, self.oi, upload(f"r{i}".encode()))
        self.forward(document, self.oi, self.sek)
        for i in range(3):
            self.forward(document, self.sek, self.oi)
            self.forward(document, self.oi, self.sek)
        self.assertEqual(few, count())


class DocumentDiagramTests(DocumentTestCase):
    def test_history_viewers_see_diagram_with_current_unit(self):
        document = self.new_document(reference="SEMA-1")
        self.forward(document, self.oi, self.sek)
        url = reverse("document_detail", args=[document.pk])
        for unit in (self.admin, self.oi):
            self.login(unit)
            response = self.client.get(url)
            html = response.content.decode()
            self.assertContains(response, '<svg class="flow-diagram"')
            self.assertNotIn("style=", html)
            self.assertNotRegex(html, r"<script(?![^>]*\bsrc=)")
            current = [n for n in response.context["diagram"]["nodes"] if "fd-current" in n["css"]]
            self.assertEqual([n["pk"] for n in current], [self.sek.pk])
        self.login(self.sek)  # elinde tutan ama tam geçmişe yetkisiz
        self.assertNotContains(self.client.get(url), "flow-diagram")
        self.login(self.dan)  # ilgisiz
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_admin_markings_hidden_from_non_admin_initiator(self):
        self.flow.units.add(self.out)  # akışta ama başlangıçtan ulaşılamayan birim
        document = self.new_document(reference="SEMA-2")
        url = reverse("document_detail", args=[document.pk])
        markers = ("Pasif)", "Ulaşılamıyor", "Dönüş yok", "fd-inactive", "fd-unreachable", "fd-noreturn", "başlangıçtan ulaşılamıyor", "dönüş yolu yok")
        self.login(self.admin)
        page = self.client.get(url)
        for marker in markers:
            self.assertContains(page, marker)
        self.assertContains(page, f"<title>{self.passive.display_name} (Dönüş yok, Pasif)</title>")
        self.login(self.oi)  # başlatan, yönetici değil
        page = self.client.get(url)
        self.assertContains(page, '<svg class="flow-diagram"')
        html = page.content.decode()
        for marker in markers:
            self.assertNotIn(marker, html)
        self.assertNotRegex(html, r"Pasif(?! Birim)")
        self.assertContains(page, f"<title>{self.passive.display_name}</title>")
        self.assertContains(page, "fd-current")
        diagram = page.context["diagram"]
        self.assertFalse(diagram["has_unreachable"] or diagram["has_no_return"])
        self.assertEqual(len(diagram["nodes"]), 6)


class DashboardTests(DocumentTestCase):
    url = "/panel/"

    def test_access(self):
        self.assertRedirects(self.client.get(self.url), f"/giris/?next={self.url}")
        self.login(self.oi)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.login(self.admin)
        self.assertEqual(self.client.get(self.url).status_code, 200)
        self.assertContains(self.client.get("/"), "Gelen Kutusu")  # açılış sayfası değişmedi
        self.assertContains(self.client.get("/"), 'href="/panel/"')
        self.login(self.oi)
        self.assertNotContains(self.client.get("/"), 'href="/panel/"')

    def test_empty_state(self):
        self.login(self.admin)
        totals = self.client.get(self.url).context["totals"]
        self.assertEqual((totals["active"], totals["completed"], totals["overdue"]), (0, 0, 0))
        self.assertEqual(totals["average_text"], "—")

    def build(self):
        old = self.new_document(reference="P-OLD")
        self.forward(old, self.oi, self.sek)
        set_age(old, days=10)  # sek'te 10 gündür, geciken
        edge = self.new_document(reference="P-EDGE")
        self.forward(edge, self.oi, self.sek)
        set_age(edge, days=2, hours=23)  # eşiğin altında
        fresh = self.new_document(reference="P-NEW")  # oi'de
        done = self.new_document(reference="P-DONE")
        self.forward(done, self.oi, self.sek)
        self.forward(done, self.sek, self.oi)
        services.complete_document(done, self.oi)
        stamp = timezone.now() - timedelta(days=20)
        Document.objects.filter(pk=done.pk).update(created_at=stamp - timedelta(days=2), completed_at=stamp)
        Document.objects.filter(pk=old.pk).update(created_at=timezone.now() - timedelta(days=40))
        return old, edge, fresh, done

    def test_counts_threshold_and_periods(self):
        self.build()
        self.login(self.admin)
        context = self.client.get(self.url).context
        totals = context["totals"]
        self.assertEqual((totals["active"], totals["completed"], totals["overdue"]), (3, 1, 1))
        # P-OLD 40 gün önce açıldı: 7/30 gün dışı; P-DONE 22 gün önce: yalnızca 30 gün; diğer ikisi her ikisinde.
        self.assertEqual((totals["opened_7"], totals["opened_30"]), (2, 3))
        self.assertEqual((totals["completed_7"], totals["completed_30"]), (0, 1))
        self.assertEqual(totals["average_text"], "2 gün")
        rows = {row["unit"]: row for row in context["per_unit"]}
        self.assertEqual((rows[self.sek]["count"], rows[self.sek]["overdue"]), (2, 1))
        self.assertEqual((rows[self.oi]["count"], rows[self.oi]["overdue"]), (1, 0))
        self.assertEqual(context["per_unit"][0]["unit"], self.sek)  # en çok bekleyen önce
        self.assertEqual(rows[self.sek]["oldest_text"], "10 gün")
        flow = next(f for f in context["flows"] if f.pk == self.flow.pk)
        self.assertEqual((flow.active_count, flow.completed_count), (3, 1))
        self.assertEqual([d.reference for d in context["longest"]], ["P-OLD", "P-EDGE", "P-NEW"])

    def test_threshold_follows_setting(self):
        self.build()
        self.login(self.admin)
        with override_settings(OVERDUE_DAYS=1):
            self.assertEqual(self.client.get(self.url).context["totals"]["overdue"], 2)
        with override_settings(OVERDUE_DAYS=30):
            self.assertEqual(self.client.get(self.url).context["totals"]["overdue"], 0)

    def test_longest_limited_to_ten_and_links_work(self):
        for index in range(12):
            self.new_document(reference=f"L-{index}")
        self.login(self.admin)
        response = self.client.get(self.url)
        self.assertEqual(len(response.context["longest"]), 10)
        link = f"/belgeler/tumu/?durum=ACTIVE&amp;birim={self.oi.pk}"
        self.assertContains(response, link)
        listing = self.client.get("/belgeler/tumu/", {"durum": "ACTIVE", "birim": self.oi.pk})
        self.assertEqual(listing.context["page"].paginator.count, 12)
        self.assertNotIn("style=", response.content.decode())

    def test_query_count_does_not_grow(self):
        self.new_document(reference="C-1")
        self.login(self.admin)
        self.client.get(self.url)
        with CaptureQueriesContext(connection) as small:
            self.client.get(self.url)
        self.build()
        for index in range(5):
            self.new_document(reference=f"C-X{index}")
        with CaptureQueriesContext(connection) as large:
            self.client.get(self.url)
        self.assertEqual(len(small), len(large))


class UnitFilterTests(DocumentTestCase):
    def test_unit_filter_combines_with_other_filters(self):
        a = self.new_document(reference="F-A")
        b = self.new_document(reference="F-B")
        self.forward(a, self.oi, self.sek)
        set_age(a, days=5)
        self.login(self.admin)
        refs = lambda **params: {d.reference for d in self.client.get("/belgeler/tumu/", params).context["page"]}
        self.assertEqual(refs(birim=self.sek.pk), {"F-A"})
        self.assertEqual(refs(birim=self.oi.pk), {"F-B"})
        self.assertEqual(refs(birim=self.sek.pk, geciken="1"), {"F-A"})
        self.assertEqual(refs(birim=self.oi.pk, geciken="1"), set())
        self.assertEqual(refs(birim=self.sek.pk, q="F-B"), set())
        self.assertEqual(refs(birim="abc"), {"F-A", "F-B"})
        self.assertEqual(refs(birim="9" * 30), {"F-A", "F-B"})


class TrackingTests(DocumentTestCase):
    url = "/belgeler/takip/"

    def test_access(self):
        self.assertRedirects(self.client.get(self.url), f"/giris/?next={self.url}")
        self.login(self.dan)  # başlatmaz, belge açmamış
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertNotContains(self.client.get("/"), "Başvurularım")
        self.login(self.oi)
        self.assertEqual(self.client.get(self.url).status_code, 200)
        self.assertContains(self.client.get("/"), "Başvurularım")

    def test_only_own_documents_with_progress_and_overdue(self):
        mine = self.new_document(reference="T-MINE")
        self.forward(mine, self.oi, self.sek, "gitti")
        self.forward(mine, self.sek, self.dan)
        set_age(mine, days=5)
        other_flow = Flow.objects.create(name="Başka Akış", start_unit=self.sek)
        other_flow.units.set([self.sek, self.oi])
        FlowTransition.objects.create(flow=other_flow, from_unit=self.sek, to_unit=self.oi)
        foreign = services.create_document(self.sek, other_flow, "T-OTHER", "", upload())
        self.login(self.oi)
        response = self.client.get(self.url)
        rows = list(response.context["page"].object_list)
        self.assertEqual([d.reference for d in rows], ["T-MINE"])
        self.assertNotContains(response, "T-OTHER")
        row = rows[0]
        self.assertEqual([s["unit"] for s in row.steps], [self.oi, self.sek, self.dan])
        self.assertEqual([s["current"] for s in row.steps], [False, False, True])
        self.assertEqual(row.last_move.kind, Movement.Kind.FORWARD)
        self.assertContains(response, "Gecikmiş")
        self.assertContains(response, 'aria-current="step"')
        self.assertContains(response, "Dolaşımda")
        self.login(self.sek)  # kendi belgesini görür, oi'ninkini görmez
        refs = [d.reference for d in self.client.get(self.url).context["page"].object_list]
        self.assertEqual(refs, ["T-OTHER"])
        self.assertNotIn("style=", response.content.decode())

    def test_status_filter_pagination_and_completed(self):
        done = self.new_document(reference="T-DONE")
        self.forward(done, self.oi, self.sek)
        self.forward(done, self.sek, self.oi)
        services.complete_document(done, self.oi)
        with mock.patch("documents.views.DOCUMENTS_PER_PAGE", 2):
            for index in range(3):
                self.new_document(reference=f"T-{index}")
            self.login(self.oi)
            first = self.client.get(self.url, {"durum": "ACTIVE"})
            self.assertEqual(first.context["page"].paginator.num_pages, 2)
            self.assertContains(first, "durum=ACTIVE&amp;page=2")
            self.assertEqual(
                {d.reference for d in self.client.get(self.url, {"durum": "COMPLETED"}).context["page"]}, {"T-DONE"}
            )
            self.assertEqual(self.client.get(self.url, {"durum": "x"}).context["status"], "")
        page = self.client.get(self.url, {"durum": "COMPLETED"})
        self.assertNotContains(page, "Gecikmiş")
        self.assertContains(page, "tamamlandı")

    def test_long_path_is_collapsed_and_queries_constant(self):
        document = self.new_document(reference="T-LONG")
        for _ in range(5):
            self.forward(document, self.oi, self.sek)
            self.forward(document, self.sek, self.oi)
        self.login(self.oi)
        steps = self.client.get(self.url).context["page"].object_list[0].steps
        self.assertEqual(len(steps), 7)
        self.assertTrue(steps[1]["ellipsis"])
        self.assertTrue(steps[-1]["current"])
        self.client.get(self.url)
        with CaptureQueriesContext(connection) as small:
            self.client.get(self.url)
        for index in range(6):
            extra = self.new_document(reference=f"T-X{index}")
            self.forward(extra, self.oi, self.sek)
        with CaptureQueriesContext(connection) as large:
            self.client.get(self.url)
        self.assertEqual(len(small), len(large))


class ExportTests(DocumentTestCase):
    def history_url(self, document, name="document_export_xlsx"):
        return reverse(name, args=[document.pk])

    def load(self, response):
        import io

        from openpyxl import load_workbook

        return load_workbook(io.BytesIO(response.content))

    def build(self):
        document = self.new_document(reference="EX-1")
        services.add_revision(document, self.oi, upload(b"v1"), "=HYPERLINK(\"http://x\")")
        self.forward(document, self.oi, self.sek, "+1+1")
        self.forward(document, self.sek, self.dan, "@SUM(A1)")
        services.return_document(document, self.dan, "-2+3\x01")
        return Document.objects.get(pk=document.pk)

    def test_workbook_contents_and_headers(self):
        document = self.build()
        self.login(self.admin)
        response = self.client.get(self.history_url(document))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        self.assertEqual(response["Content-Disposition"], 'attachment; filename="EX-1_gecmis.xlsx"')
        self.assertEqual(response["X-Content-Type-Options"], "nosniff")
        workbook = self.load(response)
        self.assertEqual(workbook.sheetnames, ["Özet", "Geçmiş"])
        summary = {row[0].value: row[1].value for row in workbook["Özet"].iter_rows(min_row=2)}
        self.assertEqual(summary["Numara"], "EX-1")
        self.assertEqual(summary["Akış"], self.flow.name)
        self.assertEqual(summary["Durum"], "Dolaşımda")
        self.assertEqual(summary["Başlatan"], "Öğrenci İşleri")
        self.assertEqual(summary["Şu anki birim"], "Sekreter")
        self.assertIsNone(summary["Tamamlanma zamanı"])
        self.assertIn("devam ediyor", summary["Toplam süre"])
        self.assertTrue(workbook["Özet"]["A1"].font.bold)
        history = workbook["Geçmiş"]
        header = [c.value for c in history[1]]
        self.assertEqual(
            header,
            ["Sıra", "Tarih-saat", "Olay", "Yapan birim", "Kimden", "Kime", "Versiyon", "Not", "Birimde kalma süresi"],
        )
        self.assertTrue(all(c.font.bold for c in history[1]))
        rows = [[c.value for c in row] for row in history.iter_rows(min_row=2)]
        self.assertEqual([r[2] for r in rows], ["Belge açıldı", "Yeni versiyon", "Gönderim", "Gönderim", "İade"])
        self.assertEqual([r[0] for r in rows], [1, 2, 3, 4, 5])
        self.assertEqual((rows[2][4], rows[2][5], rows[2][3]), ("Öğrenci İşleri", "Sekreter", "Öğrenci İşleri"))
        self.assertTrue(rows[0][8])
        self.assertGreater(history.column_dimensions["H"].width, 20)

    def test_formula_injection_stored_as_text(self):
        document = self.build()
        self.login(self.admin)
        history = self.load(self.client.get(self.history_url(document)))["Geçmiş"]
        notes = {row[7].value: row[7] for row in history.iter_rows(min_row=2)}
        for text in ('=HYPERLINK("http://x")', "+1+1", "@SUM(A1)", "-2+3"):
            self.assertIn(text, notes)
            self.assertEqual(notes[text].data_type, "s")
        import zipfile, io as _io

        archive = zipfile.ZipFile(_io.BytesIO(self.client.get(self.history_url(document)).content))
        sheets = "".join(archive.read(n).decode() for n in archive.namelist() if n.startswith("xl/worksheets/"))
        self.assertNotIn("<f>", sheets)

    def test_formula_like_reference_and_unit_names_are_text(self):
        from documents import exports

        document = self.new_document(reference="EX-2")
        self.oi.display_name = "=cmd|' /C calc'!A0"
        self.oi.save()
        document = Document.objects.select_related("flow", "created_by", "current_unit").get(pk=document.pk)
        import io as _io

        from openpyxl import load_workbook

        workbook = load_workbook(_io.BytesIO(exports.document_history_workbook(document, [])))
        cells = [c for row in workbook["Özet"].iter_rows() for c in row if isinstance(c.value, str) and c.value.startswith("=")]
        self.assertTrue(cells)
        self.assertTrue(all(c.data_type == "s" for c in cells))

    def test_dates_use_project_timezone_without_tzinfo(self):
        document = self.new_document(reference="EX-3")
        fixed = timezone.make_aware(datetime(2026, 1, 15, 12, 30), dt_timezone.utc)
        Document.objects.filter(pk=document.pk).update(created_at=fixed)
        DocumentVersion.objects.filter(document=document).update(created_at=fixed)
        self.login(self.admin)
        workbook = self.load(self.client.get(self.history_url(document)))
        stamp = workbook["Geçmiş"]["B2"].value
        self.assertIsNone(stamp.tzinfo)
        self.assertEqual((stamp.hour, stamp.minute), (14, 30))  # Asia/Famagusta = UTC+2 (kış)
        opened = {r[0].value: r[1].value for r in workbook["Özet"].iter_rows(min_row=2)}["Açılış zamanı"]
        self.assertEqual(opened, stamp)

    def test_completed_document_summary(self):
        document = self.new_document(reference="EX-4")
        self.forward(document, self.oi, self.sek)
        self.forward(document, self.sek, self.oi)
        services.complete_document(document, self.oi)
        self.login(self.oi)
        summary = {r[0].value: r[1].value for r in self.load(self.client.get(self.history_url(document)))["Özet"].iter_rows(min_row=2)}
        self.assertEqual(summary["Durum"], "Tamamlandı")
        self.assertIsNotNone(summary["Tamamlanma zamanı"])
        self.assertNotIn("devam ediyor", summary["Toplam süre"])

    def test_permissions_for_both_exports(self):
        document = self.new_document(reference="EX-5")
        self.forward(document, self.oi, self.sek)
        self.forward(document, self.sek, self.dan)
        for name in ("document_export_xlsx", "document_print"):
            url = self.history_url(document, name)
            self.client.logout()
            self.assertRedirects(self.client.get(url), f"/giris/?next={url}")
            self.login(self.oi)
            self.assertEqual(self.client.get(url).status_code, 200)
            self.login(self.admin)
            self.assertEqual(self.client.get(url).status_code, 200)
            self.login(self.dan)  # elinde tutan, tam geçmiş yok
            self.assertEqual(self.client.get(url).status_code, 403)
            self.login(self.sek)  # dokunmuş
            self.assertEqual(self.client.get(url).status_code, 403)
            self.login(self.bol)  # ilgisiz
            self.assertEqual(self.client.get(url).status_code, 404)
            self.login(self.oi)
            self.assertEqual(self.client.post(url).status_code, 405)

    def test_print_page_is_menuless_and_light(self):
        document = self.build()
        self.login(self.admin)
        response = self.client.get(self.history_url(document, "document_print"))
        html = response.content.decode()
        self.assertContains(response, 'data-theme="light"')
        self.assertNotIn("main-nav", html)
        self.assertNotIn("theme.js", html)
        self.assertNotIn("style=", html)
        self.assertNotRegex(html, r"<script(?![^>]*\bsrc=)")
        self.assertContains(response, "EX-1")
        self.assertContains(response, "-2+3")
        css = (settings.BASE_DIR / "static" / "css" / "app.css").read_text(encoding="utf-8")
        self.assertIn("@media print", css)

    def test_detail_links_only_for_history_viewers(self):
        document = self.new_document(reference="EX-6")
        self.forward(document, self.oi, self.sek)
        self.login(self.oi)
        page = self.client.get(reverse("document_detail", args=[document.pk]))
        self.assertContains(page, "Excel olarak indir")
        self.assertContains(page, "Yazdır / PDF")
        self.login(self.sek)
        page = self.client.get(reverse("document_detail", args=[document.pk]))
        self.assertNotContains(page, "Excel olarak indir")
        self.assertNotContains(page, "Yazdır / PDF")

    def test_illegal_characters_removed(self):
        document = self.build()
        self.login(self.admin)
        history = self.load(self.client.get(self.history_url(document)))["Geçmiş"]
        self.assertEqual(history["H6"].value, "-2+3")


class AllDocumentsExportTests(DocumentTestCase):
    url = "/belgeler/tumu/excel/"

    def load(self, response):
        import io

        from openpyxl import load_workbook

        return load_workbook(io.BytesIO(response.content))["Belgeler"]

    def test_access(self):
        self.assertRedirects(self.client.get(self.url), f"/giris/?next={self.url}")
        self.login(self.oi)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.login(self.admin)
        self.assertEqual(self.client.post(self.url).status_code, 405)

    def test_filters_content_and_constant_queries(self):
        self.oi.display_name = "@Öğrenci"
        self.oi.save()
        old = self.new_document(reference="EXP-OLD")
        self.forward(old, self.oi, self.sek)
        set_age(old, days=6)
        self.new_document(reference="EXP-NEW")
        self.login(self.admin)
        response = self.client.get(self.url, {"geciken": "1"})
        self.assertIn("attachment", response["Content-Disposition"])
        sheet = self.load(response)
        rows = [[c.value for c in row] for row in sheet.iter_rows(min_row=2)]
        self.assertEqual(len(rows), 1)
        self.assertEqual(
            [c.value for c in sheet[1]],
            ["Numara", "Akış", "Durum", "Başlatan", "Şu anki birim", "Açılış", "Bekleme süresi", "Gecikmiş mi"],
        )
        self.assertEqual((rows[0][0], rows[0][2], rows[0][4], rows[0][7]), ("EXP-OLD", "Dolaşımda", "Sekreter", "Evet"))
        self.assertEqual((sheet["D2"].value, sheet["D2"].data_type), ("@Öğrenci", "s"))
        self.assertEqual(rows[0][6], "6 gün")
        self.assertEqual(len(list(self.load(self.client.get(self.url)).iter_rows(min_row=2))), 2)
        self.assertEqual(len(list(self.load(self.client.get(self.url, {"birim": self.sek.pk})).iter_rows(min_row=2))), 1)
        self.client.get(self.url)
        with CaptureQueriesContext(connection) as small:
            self.client.get(self.url)
        for index in range(8):
            self.new_document(reference=f"EXP-{index}")
        with CaptureQueriesContext(connection) as large:
            self.client.get(self.url)
        self.assertEqual(len(small), len(large))

    def test_row_limit_redirects_with_message(self):
        self.new_document(reference="LIM-1")
        self.new_document(reference="LIM-2")
        self.login(self.admin)
        with mock.patch("documents.views.EXPORT_MAX_ROWS", 1):
            response = self.client.get(self.url, {"durum": "ACTIVE"})
        self.assertRedirects(response, "/belgeler/tumu/?durum=ACTIVE", fetch_redirect_response=False)
        self.assertContains(self.client.get("/belgeler/tumu/"), "satır sınırını aşıyor")

    def test_list_page_link_keeps_filters(self):
        self.login(self.admin)
        page = self.client.get("/belgeler/tumu/", {"durum": "ACTIVE", "page": "1"})
        self.assertContains(page, 'href="/belgeler/tumu/excel/?durum=ACTIVE"')
