"""The look of the site: the national graphic charter (release 1.6, approved from the mock-ups on 2026-12-08). The
charter's header band on every page, the theme with the charter's colours and fonts, the login page, the files."""

import re
import xml.etree.ElementTree as ElementTree
from pathlib import Path

from django.conf import settings
from django.test import Client, TestCase

from accounts.models import User

from .base import TeamTestCase

STATIC = Path(settings.BASE_DIR) / "static"

# The band's words in each language: the State, its motto, the ministry, the directorate
BAND = {
    "en": ("Islamic Republic of Mauritania", "Honour - Fraternity - Justice",
           "Ministry of Digital Transformation and Administrative Modernization",
           "Directorate of Development and Interoperability"),
    "fr": ("République Islamique de Mauritanie", "Honneur - Fraternité - Justice",
           "Ministère de la Transformation Numérique et de la Modernisation de l'Administration",
           "Direction du Développement et de l'Interopérabilité"),
    "ar": ("الجمهورية الإسلامية الموريتانية", "شرف - إخاء - عدل", "وزارة التحول الرقمي وعصرنة الإدارة",
           "مديرية التطوير والتشغيل البيني"),
}


def band_of(html):
    """The band's HTML, from its start to the menu (or to the page's content on the login pages)."""
    start = html.index('<div class="rim-band">')
    ends = [index for index in (html.find("<header", start), html.find('<div class="auth-shell">', start)) if index > 0]
    return html[start:min(ends)]


class BandTests(TeamTestCase):
    def test_pages_show_the_band_and_the_theme(self):
        self.login(self.omar)
        html = self.client.get("/").content.decode()
        self.assertIn("css/theme.css", html)
        band = band_of(html)
        self.assertIn('<img class="rim-emblem" src="/static/img/emblem.svg" alt="">', band)
        for text in BAND["en"]:
            self.assertIn(text, band)
        self.assertIn("img/favicon.png", html)
        self.assertIn("MTNMA", html)  # the footer, as before
        for page in (html, Client().get("/login/").content.decode(), Client().get("/password-reset/").content.decode()):
            self.assertNotIn("{#", page)  # a template comment over several lines would show as text
        for old in ("gov-bar", "img/logo.png"):  # today's ministry bar is gone
            self.assertNotIn(old, html)

    def test_the_band_follows_the_language(self):
        self.login(self.omar)
        for code, texts in BAND.items():
            with self.subTest(code=code):
                User.objects.filter(pk=self.omar.pk).update(language=code)
                band = band_of(self.client.get("/").content.decode())
                for text in texts:
                    self.assertIn(text, band)

    def test_the_band_is_printed(self):
        # Paper reports keep it at the top, as they kept the ministry bar: it is never hidden on paper
        self.login(self.omar)
        html = self.client.get(f"/projects/{self.project.pk}/").content.decode()
        self.assertIn('<div class="rim-band">', html)
        css = (STATIC / "css" / "theme.css").read_text(encoding="utf-8")
        self.assertIn("print-color-adjust: exact", css)  # in its colours
        start = css.index("@media print {")
        print_rules = css[start:css.index("\n}\n", start)]
        self.assertIn(".rim-directorate { display: block; }", print_rules)  # its directorate too, whatever the width
        self.assertNotIn("rim-band", print_rules)  # nothing hides the band on paper


class ThemeTests(TestCase):
    def setUp(self):
        self.css = (STATIC / "css" / "theme.css").read_text(encoding="utf-8")

    def test_the_charters_colours(self):
        for colour in ("--rim-green: #00A95C", "--rim-red: #D01C1F", "--rim-gold: #FFD700",
                       "--tblr-primary: var(--rim-green-700)", "--rim-green-700: #007A43"):
            self.assertIn(colour, self.css)

    def test_the_charters_fonts_are_in_the_app(self):
        urls = re.findall(r"url\(['\"]?([^)'\"]+)['\"]?\)", self.css)
        self.assertTrue(urls)
        for url in urls:
            with self.subTest(url=url):
                self.assertTrue((STATIC / "css" / url).resolve().exists())
        for name in ("LouguiyaFR.ttf", "LouguiyaFR-Bold.ttf", "Louguiya.ttf", "Louguiya-Bold.ttf",
                     "noto-sans-arabic-arabic-400-normal.woff2"):
            self.assertIn(f"../vendor/fonts/{name}", urls)
        self.assertNotIn("inter-latin", self.css)  # the old Latin font is no longer used

    def test_the_emblem_is_a_drawing_in_the_charters_colours(self):
        svg = (STATIC / "img" / "emblem.svg").read_text(encoding="utf-8")
        root = ElementTree.fromstring(svg)
        self.assertEqual(root.tag, "{http://www.w3.org/2000/svg}svg")
        self.assertGreater(len(root.findall(".//{http://www.w3.org/2000/svg}path")), 50)
        for colour in ("#00A95C", "#FFD700", "#D01C1F"):
            self.assertIn(colour, svg)
        self.assertTrue((STATIC / "img" / "favicon.png").exists())


class LoginDesignTests(TestCase):
    def test_login_page_has_the_band_the_app_and_the_same_form(self):
        html = Client().get("/login/").content.decode()
        for text in BAND["en"][:3]:
            self.assertIn(text, band_of(html))
        self.assertIn("auth-shell", html)
        app = html[html.index('<div class="auth-app">'):html.index('<div class="card card-md">')]
        for text in ("Mchariee", "IT department project management", "Directorate of Development and Interoperability"):
            self.assertIn(text, app)
        self.assertNotIn("auth-brand", html)  # today's green side panel is gone
        for needle in ('id="id_username"', 'id="id_password"', 'name="next"', "csrfmiddlewaretoken"):
            self.assertIn(needle, html)

    def test_login_page_in_arabic(self):
        client = Client()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = "ar"
        html = client.get("/login/").content.decode()
        self.assertIn('dir="rtl"', html)
        for text in BAND["ar"][:3]:
            self.assertIn(text, band_of(html))
        self.assertIn("مديرية التطوير والتشغيل البيني", html[html.index('<div class="auth-app">'):])

    def test_the_pages_around_the_login_look_the_same(self):
        html = Client().get("/password-reset/").content.decode()
        self.assertIn('<div class="rim-band">', html)
        self.assertIn('<div class="auth-app">', html)
        self.assertNotIn("auth-brand", html)


class AppNameTests(TeamTestCase):
    def test_app_name_follows_the_language(self):
        self.login(self.omar)
        for code, name in (("en", "Mchariee"), ("fr", "Mchariee"), ("ar", "مشاريعي")):
            with self.subTest(code=code):
                User.objects.filter(pk=self.omar.pk).update(language=code)
                html = self.client.get("/").content.decode()
                self.assertIn(f'navbar-brand pe-0 pe-md-3">{name}</a>', html)
                self.assertIn(f"· {name}</title>", html)
                self.assertNotIn("IT Projects", html)  # no language shows the old English name
