from decimal import Decimal
from pathlib import Path

from django.conf import settings
from django.template.loader import get_template
from django.test import Client, SimpleTestCase
from django.urls import reverse
from django.utils.formats import number_format
from django.utils.translation import override

from config.niron_language import ui


class LanguageTests(SimpleTestCase):
    def test_all_templates_compile(self):
        root = Path(settings.BASE_DIR) / "templates"
        for path in root.rglob("*.html"):
            with self.subTest(page=path):
                get_template(path.relative_to(root).as_posix())

    def test_switch_with_csrf(self):
        client = Client(enforce_csrf_checks=True)
        url = reverse("login") + "?next=/orders/"
        for lang, label in [("km", "ចូលប្រព័ន្ធ"), ("en", "Sign In")]:
            self.assertEqual(client.get(url).status_code, 200)
            post = client.post(reverse("set_language"), {
                "csrfmiddlewaretoken": client.cookies["csrftoken"].value,
                "language": lang, "next": url,
            })
            self.assertEqual(post.url, url)
            self.assertEqual(post.cookies[settings.LANGUAGE_COOKIE_NAME].value, lang)
            page = client.get(url)
            self.assertContains(page, label)
            self.assertContains(page, f'<html lang="{lang}">')
            self.assertEqual(page["Content-Language"], lang)

    def test_price_and_choice_values(self):
        from django import forms
        class Example(forms.Form):
            status = forms.ChoiceField(choices=[("PENDING", "Pending")])
        with override("km"):
            rendered = str(Example()["status"])
            self.assertIn('value="PENDING"', rendered)
            self.assertIn("រង់ចាំ", rendered)
            self.assertEqual(number_format(Decimal("15.25")), "15.25")
            self.assertEqual(ui("NR-1048"), "NR-1048")
            self.assertIn("data:font/ttf;base64,", get_template("language_styles.html").render({"print_mode": True}))
