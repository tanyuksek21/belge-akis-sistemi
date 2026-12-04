import hashlib
import shutil
import tempfile
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.files.storage import default_storage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from flows.models import Flow, FlowTransition

from . import services
from .models import Document, DocumentVersion, Movement, Notification, version_label
from .storage import clean_original_name, download_name, safe_extension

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
        self.assertRegex(version.file.name, rf"^documents/{document.pk}/[0-9a-f]{{32}}\.php$")
        long_doc = self.new_document(name="é" * 500 + ".pdf", reference="uzun")
        long_version = long_doc.versions.get()
        self.assertLessEqual(len(long_version.original_filename), 255)
        self.assertRegex(long_version.file.name, rf"^documents/{long_doc.pk}/[0-9a-f]{{32}}\.pdf$")
        self.assertTrue(default_storage.exists(version.file.name))
        self.assertFalse(list(Path(self.media).glob("*.php")))

    def test_no_orphan_file_when_rule_fails_after_upload_check(self):
        document = self.new_document()
        before = stored_files(self.media)
        with self.assertRaises(services.DocumentError):
            services.add_revision(document, self.oi, upload(), "x" * 600)
        with self.assertRaises(services.DocumentError):
            services.add_revision(document, self.sek, upload())
        self.assertEqual(before, stored_files(self.media))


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
        with self.assertNumQueries(6) as context:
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
