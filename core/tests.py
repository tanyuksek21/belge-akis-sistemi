from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse


class InboxTests(TestCase):
    def test_anonymous_redirected_to_login(self):
        response = self.client.get("/")
        self.assertRedirects(response, f"{reverse('login')}?next=/")

    def test_authenticated_sees_inbox(self):
        unit = get_user_model().objects.create_user("birim", password="x-Gizli-123", display_name="Kayıt")
        self.client.force_login(unit)
        response = self.client.get("/")
        self.assertContains(response, "Bekleyen belge yok")
        self.assertContains(response, "Kayıt")

    @override_settings(BRAND_LOGO="img/yok.svg", BRAND_FAVICON="img/yok.png")
    def test_missing_logo_does_not_break_page(self):
        response = self.client.get(reverse("login"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Belge Akış Sistemi")
        self.assertNotContains(response, "yok.svg")
