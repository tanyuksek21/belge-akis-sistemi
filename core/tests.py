import os
import subprocess
import sys

from django.conf import settings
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


class SettingsEnvironmentTests(TestCase):
    def load_settings(self, **env):
        base = {k: v for k, v in os.environ.items() if k not in {"DEBUG", "SECRET_KEY", "MAX_UPLOAD_MB", "OVERDUE_DAYS", "SECURE_HSTS_SECONDS", "USE_HTTPS"}}
        return subprocess.run(
            [sys.executable, "-c", "import config.settings as s; print(s.MAX_UPLOAD_MB, s.TIME_ZONE)"],
            cwd=settings.BASE_DIR,
            env={**base, "DJANGO_SETTINGS_MODULE": "config.settings", **env},
            capture_output=True,
            text=True,
        )

    def test_placeholder_and_short_secret_keys_rejected_when_debug_off(self):
        for key in ("degistirin-uzun-rastgele-bir-deger", "kisa-anahtar", "x" * 49):
            result = self.load_settings(DEBUG="0", SECRET_KEY=key)
            self.assertNotEqual(result.returncode, 0, key)
            self.assertIn("ImproperlyConfigured", result.stderr)
            self.assertIn("secrets.token_urlsafe(50)", result.stderr)

    def test_missing_secret_key_rejected_when_debug_off(self):
        result = self.load_settings(DEBUG="0")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("SECRET_KEY", result.stderr)

    def test_long_secret_key_and_empty_numeric_values_accepted(self):
        result = self.load_settings(
            DEBUG="0", SECRET_KEY="k" * 60, MAX_UPLOAD_MB="", SECURE_HSTS_SECONDS="", USE_HTTPS="1"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.split(), ["25", "Asia/Famagusta"])

    def test_non_numeric_value_gives_clear_error(self):
        result = self.load_settings(DEBUG="1", MAX_UPLOAD_MB="abc")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("MAX_UPLOAD_MB", result.stderr)

    def test_overdue_days_defaults_and_validation(self):
        script = "import config.settings as s; print(s.OVERDUE_DAYS)"
        base = {k: v for k, v in os.environ.items() if k not in {"DEBUG", "SECRET_KEY", "OVERDUE_DAYS"}}

        def run(**env):
            return subprocess.run(
                [sys.executable, "-c", script],
                cwd=settings.BASE_DIR,
                env={**base, "DJANGO_SETTINGS_MODULE": "config.settings", "DEBUG": "1", **env},
                capture_output=True,
                text=True,
            )

        self.assertEqual(run().stdout.strip(), "3")
        self.assertEqual(run(OVERDUE_DAYS="").stdout.strip(), "3")
        self.assertEqual(run(OVERDUE_DAYS="7").stdout.strip(), "7")
        for bad in ("0", "-2", "abc", "1.5"):
            result = run(OVERDUE_DAYS=bad)
            self.assertNotEqual(result.returncode, 0, bad)
            self.assertIn("OVERDUE_DAYS", result.stderr)

    def test_debug_allows_missing_secret_key(self):
        self.assertEqual(self.load_settings(DEBUG="1").returncode, 0)


class ConfigurationTests(TestCase):
    def test_size_limit_middleware_runs_right_after_security_middleware(self):
        self.assertEqual(settings.MIDDLEWARE[0], "django.middleware.security.SecurityMiddleware")
        self.assertEqual(settings.MIDDLEWARE[1], "core.middleware.RequestSizeLimitMiddleware")

    def test_data_upload_limit_is_not_tied_to_file_limit(self):
        self.assertEqual(settings.DATA_UPLOAD_MAX_MEMORY_SIZE, 2_621_440)


class LoggingTests(TestCase):
    SCRIPT = """
import django
django.setup()
from django.conf import settings
from django.test import Client
from django.urls import path

def boom(request):
    raise RuntimeError("kaput")

urlpatterns = [path("boom/", boom)]
settings.ROOT_URLCONF = __name__
Client(raise_request_exception=False).get("/boom/")
"""

    def error_lines(self, debug):
        env = {k: v for k, v in os.environ.items() if k not in {"DEBUG", "SECRET_KEY", "ALLOWED_HOSTS"}}
        env.update(
            DEBUG=debug,
            SECRET_KEY="k" * 60,
            ALLOWED_HOSTS="testserver",
            DJANGO_SETTINGS_MODULE="config.settings",
            PYTHONPATH=str(settings.BASE_DIR),
        )
        result = subprocess.run(
            [sys.executable, "-c", self.SCRIPT], env=env, capture_output=True, text=True, cwd=settings.BASE_DIR
        )
        return result.stderr.count("Internal Server Error: /boom/")

    def test_errors_reach_stderr_exactly_once(self):
        self.assertEqual(self.error_lines("0"), 1)
        self.assertEqual(self.error_lines("1"), 1)


class ThemeTests(TestCase):
    def test_theme_script_is_loaded_synchronously_in_head_and_button_present(self):
        response = self.client.get(reverse("login"))
        html = response.content.decode()
        head = html.split("</head>")[0]
        self.assertRegex(head, r'<script src="[^"]*theme[^"]*\.js"></script>')
        self.assertNotIn("defer", head.split("<script")[1].split(">")[0])
        self.assertContains(response, 'id="theme-toggle"')
        self.assertContains(response, 'aria-pressed="false"')

    def test_no_inline_scripts_or_styles(self):
        unit = get_user_model().objects.create_user("birim", password="x-Gizli-123", display_name="Kayıt")
        self.client.force_login(unit)
        for url in ("/", reverse("login")):
            html = self.client.get(url).content.decode()
            self.assertNotRegex(html, r"<script(?![^>]*\bsrc=)")
            self.assertNotIn("style=", html)

    def test_stylesheet_defines_both_themes(self):
        css = (settings.BASE_DIR / "static" / "css" / "app.css").read_text(encoding="utf-8")
        self.assertIn('[data-theme="dark"]', css)
        self.assertIn("prefers-color-scheme: dark", css)
