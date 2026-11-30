"""External accounts (release 1.6, accounts.middleware.ExternalAccountMiddleware): someone outside the ministry who opens
tickets and sees only them. Deny by default: every address that isn't on the middleware's short list is "Page not
found" for them, whatever it shows, so a page added later can never show them anything."""

import re
import shutil
import tempfile

from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import URLPattern, URLResolver, get_resolver, reverse

from accounts.middleware import ExternalAccountMiddleware
from accounts.models import User, people_who_can_work, role_change_error
from projects.models import Comment, Notification, ProjectMember, Task, Ticket

from .base import TeamTestCase


@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class ExternalTestCase(TeamTestCase):
    """Xena is an external account with one ticket; Sara has one too."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        User.objects.update(language="en")
        cls.xena = User.objects.create_user("xena", "xena@partner.example", first_name="Xena",
                                            role=User.Role.EXTERNAL, language="en")
        cls.her_ticket = Ticket.objects.create(title="Access to the portal", opened_by=cls.xena,
                                               file=SimpleUploadedFile("screen.png", b"not really a png"))
        cls.saras_ticket = Ticket.objects.create(title="Sara's printer", opened_by=cls.sara)
        Comment.objects.create(task=cls.task, author=cls.sara, body="Secret rack plan")

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(settings.MEDIA_ROOT, ignore_errors=True)


class DenyByDefaultTests(ExternalTestCase):
    def every_address(self):
        """(name, address) for every address of the app, the admin panel included, filled with real objects."""
        def walk(patterns, prefix="", namespace=""):
            for pattern in patterns:
                if isinstance(pattern, URLResolver):
                    space = f"{pattern.namespace}:" if pattern.namespace else namespace
                    yield from walk(pattern.url_patterns, prefix + str(pattern.pattern), space)
                elif isinstance(pattern, URLPattern) and pattern.name:
                    yield namespace + pattern.name, prefix + str(pattern.pattern)

        values = {"pk": self.task.pk, "project_pk": self.project.pk, "task_pk": self.task.pk, "user_pk": self.sara.pk,
                  "uidb64": "MQ", "token": "x", "path": "attachments/x.pdf", "object_id": self.task.pk,
                  "app_label": "projects", "model_name": "task", "content_type_id": 1, "version_id": 1}
        for name, route in walk(get_resolver().url_patterns):
            keys = re.findall(r"<(?:\w+:)?(\w+)>", route) + re.findall(r"\(\?P<(\w+)>", route)
            try:
                yield name, reverse(name, kwargs={key: values.get(key, 1) for key in keys})
            except Exception:  # an admin address with a pattern of its own: its plain prefix is enough
                continue

    def test_every_address_but_the_short_list_is_page_not_found(self):
        self.login(self.xena)
        allowed = ExternalAccountMiddleware.ALLOWED | {"home"}
        checked = 0
        for name, address in self.every_address():
            if name.split(":")[-1] in allowed or name in allowed:
                continue
            for method in ("get", "post"):
                with self.subTest(address=name, method=method):
                    response = getattr(self.client, method)(address, {"status": "done", "title": "x"})
                    self.assertEqual(response.status_code, 404, address)
                    checked += 1
        self.assertGreater(checked, 120)  # the app's pages and the admin panel's

    def test_nothing_of_the_projects_leaks_through_the_pages_they_may_open(self):
        Notification.objects.create(recipient=self.xena, kind="ticket_closed", ticket=self.her_ticket, actor=self.amina)
        self.login(self.xena)
        for address in ("/tickets/", "/tickets/new/", f"/tickets/{self.her_ticket.pk}/", "/notifications/",
                        "/profile/"):
            with self.subTest(address=address):
                html = self.client.get(address).content.decode()
                for secret in ("Firewall", "Install the firewall", "Secret rack plan", "Sara's printer",
                               'href="/projects/', 'href="/my-tasks/', 'href="/dashboard/', 'href="/activity/',
                               'href="/feedback/', "Email notifications"):
                    self.assertNotIn(secret, html)
        self.assertRedirects(self.client.get("/"), "/tickets/")

    def test_their_own_tickets_only(self):
        self.login(self.xena)
        self.assertEqual([t.title for t in self.client.get("/tickets/").context["tickets"]], ["Access to the portal"])
        self.assertEqual(self.client.get(f"/tickets/{self.saras_ticket.pk}/").status_code, 404)
        self.assertEqual(self.client.get(f"/tickets/{self.saras_ticket.pk}/file/").status_code, 404)
        self.assertEqual(self.client.get("/tickets/queue/").status_code, 404)
        response = self.client.get(f"/tickets/{self.her_ticket.pk}/file/")
        self.assertEqual(response.status_code, 200)
        b"".join(response.streaming_content)
        self.client.post("/tickets/new/", {"title": "A second one"})
        self.assertTrue(Ticket.objects.filter(title="A second one", opened_by=self.xena).exists())
        self.assertTrue(Notification.objects.filter(kind="ticket_new", recipient=self.amina).exists())
        self.client.post(f"/tickets/{self.her_ticket.pk}/close/", {"reason": "Solved by our team"})
        self.assertEqual(Ticket.objects.get(pk=self.her_ticket.pk).status, "closed")
        self.client.post(f"/tickets/{self.her_ticket.pk}/convert/", {"project": self.project.pk, "title": "x"})
        self.assertFalse(Task.objects.filter(title="x").exists())


class RoleTests(ExternalTestCase):
    def test_never_in_a_team_never_given_work(self):
        self.assertNotIn(self.xena, people_who_can_work())
        self.login(self.omar)
        self.assertNotContains(self.client.get(f"/projects/{self.project.pk}/"), f'value="{self.xena.pk}"')
        self.client.post(f"/projects/{self.project.pk}/team/add/", {"person": self.xena.pk})
        self.assertFalse(ProjectMember.objects.filter(user=self.xena).exists())
        self.login(self.amina)
        self.client.post(f"/administration/users/{self.xena.pk}/projects/add/", {"project": self.project.pk})
        self.assertFalse(ProjectMember.objects.filter(user=self.xena).exists())

    def test_becoming_external_needs_no_project_work(self):
        self.assertIn("they manage 1 project(s)", role_change_error(self.omar, User.Role.EXTERNAL))
        self.assertIn("they are in the team of 1 project(s)", role_change_error(self.sara, User.Role.EXTERNAL))
        self.assertIsNone(role_change_error(self.karim, User.Role.EXTERNAL))
        self.assertIn("always an admin", role_change_error(self.amina, User.Role.EXTERNAL, is_superuser=True))

    def test_an_admin_makes_an_external_account(self):
        self.login(self.amina)
        response = self.client.get(f"/administration/users/{self.karim.pk}/")
        self.assertContains(response, "External (tickets only)")

    def test_the_role_in_three_languages(self):
        for language, label in (("fr", "Externe (tickets seulement)"), ("ar", "خارجي (التذاكر فقط)")):
            with self.subTest(language=language):
                User.objects.filter(pk=self.xena.pk).update(language=language)
                self.login(self.xena)
                self.assertContains(self.client.get("/tickets/"), label)  # in the user menu
