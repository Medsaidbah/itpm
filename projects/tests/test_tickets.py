"""Tickets (release 1.6, projects/tickets.py): every active account except executives opens them; a ticket is Open or
Closed; admins make a task of it (the normal task path) and it closes by itself when that task is done; an admin or
the person who opened it closes it with a reason. The person who opened it sees only the ticket; executives read the
queue."""

import shutil
import tempfile
from unittest import mock

from django.conf import settings
from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext

from accounts.models import User
from projects.models import Notification, Project, Task, Ticket
from projects.tickets import OPEN_TICKETS_LIMIT

from .base import TeamTestCase


@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class TicketTestCase(TeamTestCase):
    """Sara and Karim open tickets; Amina and Zara are admins; Eva is an executive. Karim is in no project."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        User.objects.update(language="en")
        cls.eva = User.objects.create_user("eva", "eva@example.com", first_name="Eva", role=User.Role.EXECUTIVE)
        cls.zara = User.objects.create_user("zara", "zara@example.com", first_name="Zara", role=User.Role.ADMIN)

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(settings.MEDIA_ROOT, ignore_errors=True)

    def open_one(self, person, title="A new laptop", **extra):
        self.login(person)
        return self.client.post("/tickets/new/", {"title": title, "description": "Mine is broken", **extra})

    def fresh(self, ticket):
        return Ticket.objects.get(pk=ticket.pk)


class OpeningTests(TicketTestCase):
    def test_a_person_opens_a_ticket_and_the_admins_are_told(self):
        response = self.open_one(self.sara, file=SimpleUploadedFile("quote.pdf", b"%PDF-1.4 quote"))
        ticket = Ticket.objects.get()
        self.assertRedirects(response, f"/tickets/{ticket.pk}/")
        self.assertEqual((ticket.opened_by, ticket.status, ticket.get_status_display()), (self.sara, "open", "Open"))
        self.assertEqual(ticket.filename, "quote.pdf")
        self.assertEqual({n.recipient for n in Notification.objects.filter(kind="ticket_new")}, {self.amina, self.zara})
        self.assertEqual(sorted(email.to[0] for email in mail.outbox), ["amina@example.com", "zara@example.com"])
        self.assertEqual(mail.outbox[0].subject, "New ticket: A new laptop")

    def test_an_executive_cant_open_one(self):
        self.login(self.eva)
        self.assertEqual(self.client.get("/tickets/new/").status_code, 403)
        self.assertEqual(self.open_one(self.eva).status_code, 403)
        self.assertNotContains(self.client.get("/"), 'href="/tickets/"')
        self.assertContains(self.client.get("/"), 'href="/tickets/queue/"')
        self.login(self.sara)
        self.assertContains(self.client.get("/"), 'href="/tickets/"')
        self.assertNotContains(self.client.get("/"), 'href="/tickets/queue/"')

    def test_the_file_follows_the_rule_of_task_files(self):
        with mock.patch("projects.forms.MAX_UPLOAD_MB", 0):
            self.assertContains(self.open_one(self.sara, file=SimpleUploadedFile("big.zip", b"1234")),
                                "This file is too big")
        self.assertFalse(Ticket.objects.exists())

    def test_at_most_ten_open_per_person(self):
        self.assertEqual(OPEN_TICKETS_LIMIT, 10)
        for number in range(OPEN_TICKETS_LIMIT):
            Ticket.objects.create(title=f"Old {number}", opened_by=self.sara)
        self.login(self.sara)
        self.assertContains(self.client.get("/tickets/new/"), "You already have 10 open tickets")
        self.open_one(self.sara, title="One too many")
        self.assertFalse(Ticket.objects.filter(title="One too many").exists())
        Ticket.objects.filter(title="Old 0").update(status="closed")
        self.open_one(self.sara, title="Now it fits")
        self.assertTrue(Ticket.objects.filter(title="Now it fits").exists())


class HandlingTests(TicketTestCase):
    def setUp(self):
        self.open_one(self.karim, file=SimpleUploadedFile("quote.pdf", b"%PDF-1.4 quote"))
        self.ticket = Ticket.objects.get()
        mail.outbox.clear()
        Notification.objects.all().delete()

    def convert(self, person=None, **changes):
        self.login(person or self.amina)
        data = {"project": self.project.pk, "title": "Give Karim a laptop", "priority": "high",
                "assignee": self.sara.pk, **changes}
        return self.client.post(f"/tickets/{self.ticket.pk}/convert/", data)

    def test_making_a_task_by_the_normal_path(self):
        response = self.convert()
        ticket = self.fresh(self.ticket)
        task = ticket.task
        self.assertRedirects(response, f"/tasks/{task.pk}/")
        self.assertEqual((ticket.status, ticket.converted_by), ("open", self.amina))  # still open: work to do
        self.assertEqual((task.project, task.status, task.priority, task.assignee),
                         (self.project, "todo", "high", self.sara))
        self.assertIn("From the ticket of Karim", task.description)
        self.assertEqual(task.history.latest().history_user, self.amina)
        copied = task.attachments.get().filename  # (the storage adds a suffix when the name is taken)
        self.assertTrue(copied.startswith("quote") and copied.endswith(".pdf"), copied)
        self.assertTrue(Notification.objects.filter(kind="assigned", recipient=self.sara).exists())
        self.assertEqual(Notification.objects.get(kind="ticket_converted").recipient, self.karim)

    def test_it_closes_by_itself_when_the_task_is_done(self):
        self.convert()
        task = self.fresh(self.ticket).task
        self.login(self.karim)
        page = self.client.get(f"/tickets/{self.ticket.pk}/").content.decode()
        self.assertIn("taken in hand", page)
        self.assertNotIn(f"/tasks/{task.pk}/", page)  # never the task
        self.assertEqual(self.client.get(f"/tasks/{task.pk}/").status_code, 404)
        self.login(self.sara)
        self.client.post(f"/tasks/{task.pk}/status/", {"status": "awaiting_approval"})  # approval in every project
        self.assertEqual(self.fresh(self.ticket).status, "open")
        self.login(self.omar)
        self.client.post(f"/tasks/{task.pk}/status/", {"status": "done"})  # approved
        ticket = self.fresh(self.ticket)
        self.assertEqual((ticket.status, ticket.closed_by, ticket.closed_by_its_task), ("closed", self.omar, True))
        self.assertEqual(Notification.objects.get(kind="ticket_closed").recipient, self.karim)
        self.assertIn("Ticket closed: A new laptop", [email.subject for email in mail.outbox])
        self.login(self.karim)
        self.assertContains(self.client.get(f"/tickets/{self.ticket.pk}/"), "the work is done")

    def test_every_task_rule_applies(self):
        self.convert()
        task = self.fresh(self.ticket).task
        self.login(self.sara)
        self.client.post(f"/tasks/{task.pk}/status/", {"status": "done"})
        self.assertEqual(Task.objects.get(pk=task.pk).status, "todo")  # approval first, like any task
        self.assertEqual(self.fresh(self.ticket).status, "open")

    def test_an_archived_project_isnt_offered(self):
        from projects.archive import archive_project

        archived = Project.objects.create(name="Old", manager=self.omar)
        archive_project(archived, by=self.omar)
        self.login(self.amina)
        self.assertNotContains(self.client.get(f"/tickets/{self.ticket.pk}/"), ">Old</option>")
        self.convert(project=archived.pk)
        self.convert(title="")
        self.assertIsNone(self.fresh(self.ticket).task)

    def test_closing_needs_a_reason_admins_and_the_opener_close(self):
        self.login(self.amina)
        for reason in ("", "   "):
            self.client.post(f"/tickets/{self.ticket.pk}/close/", {"reason": reason})
            self.assertEqual(self.fresh(self.ticket).status, "open")
        self.client.post(f"/tickets/{self.ticket.pk}/close/", {"reason": " Out of stock "})
        ticket = self.fresh(self.ticket)
        self.assertEqual((ticket.status, ticket.close_reason, ticket.closed_by), ("closed", "Out of stock", self.amina))
        self.assertEqual(Notification.objects.get(kind="ticket_closed").recipient, self.karim)
        email = next(email for email in mail.outbox if email.to == ["karim@example.com"])
        self.assertIn("Out of stock", email.body)
        self.login(self.karim)
        self.assertContains(self.client.get(f"/tickets/{self.ticket.pk}/"), "Out of stock")

    def test_the_opener_closes_their_own(self):
        self.login(self.karim)
        self.assertContains(self.client.get(f"/tickets/{self.ticket.pk}/"), 'id="close-form"')
        self.assertNotContains(self.client.get(f"/tickets/{self.ticket.pk}/"), 'id="convert-form"')
        self.client.post(f"/tickets/{self.ticket.pk}/close/", {"reason": "It works again"})
        self.assertEqual(self.fresh(self.ticket).closed_by, self.karim)
        self.assertFalse(Notification.objects.filter(kind="ticket_closed").exists())  # nobody to tell

    def test_only_admins_convert_and_only_once(self):
        for person, status in ((self.eva, 403), (self.karim, 403), (self.omar, 404)):
            with self.subTest(person=person.username):
                self.assertEqual(self.convert(person).status_code, status)
        for person, status in ((self.eva, 403), (self.omar, 404), (self.sara, 404)):
            with self.subTest(close=person.username):
                self.login(person)
                self.assertEqual(self.client.post(f"/tickets/{self.ticket.pk}/close/",
                                                  {"reason": "No"}).status_code, status)
        self.assertEqual(self.fresh(self.ticket).status, "open")
        self.login(self.eva)
        page = self.client.get(f"/tickets/{self.ticket.pk}/")
        self.assertNotContains(page, 'id="convert-form"')
        self.assertNotContains(page, 'id="close-form"')
        self.convert()
        self.convert()
        self.assertEqual(Task.objects.filter(title="Give Karim a laptop").count(), 1)

    def test_the_queue(self):
        for person in (self.amina, self.eva):
            self.login(person)
            self.assertContains(self.client.get("/tickets/queue/"), "A new laptop")
        for person in (self.omar, self.sara, self.karim):
            self.login(person)
            self.assertEqual(self.client.get("/tickets/queue/").status_code, 403)
        self.convert()
        self.login(self.amina)
        self.assertNotContains(self.client.get("/tickets/queue/"), "A new laptop")  # handled: not "to handle"
        self.assertContains(self.client.get("/tickets/queue/?state=in_hand"), "A new laptop")

        def count():
            with CaptureQueriesContext(connection) as captured:
                self.client.get("/tickets/queue/?state=all")
            return len(captured)

        before = count()
        for number in range(4):
            Ticket.objects.create(title=f"More {number}", opened_by=self.sara)
        self.assertEqual(count(), before)

    def test_each_person_sees_only_their_own(self):
        Ticket.objects.create(title="Sara's screen", opened_by=self.sara)
        self.login(self.sara)
        self.assertEqual([t.title for t in self.client.get("/tickets/").context["tickets"]], ["Sara's screen"])
        self.assertEqual(self.client.get(f"/tickets/{self.ticket.pk}/").status_code, 404)
        self.assertEqual(self.client.get(f"/tickets/{self.ticket.pk}/file/").status_code, 404)
        self.login(self.amina)
        response = self.client.get(f"/tickets/{self.ticket.pk}/file/")
        self.assertIn("attachment", response["Content-Disposition"])
        b"".join(response.streaming_content)

    def test_french_and_arabic(self):
        Notification.objects.create(recipient=self.amina, kind="ticket_new", ticket=self.ticket, actor=self.karim)
        for language, words in (("fr", ("File des tickets", "En faire une tâche", "a ouvert le ticket")),
                                ("ar", ("قائمة التذاكر", "تحويلها إلى مهمة", "التذكرة"))):
            with self.subTest(language=language):
                User.objects.filter(pk=self.amina.pk).update(language=language)
                self.login(self.amina)
                self.assertContains(self.client.get("/tickets/queue/"), words[0])
                self.assertContains(self.client.get(f"/tickets/{self.ticket.pk}/"), words[1])
                self.assertContains(self.client.get("/notifications/"), words[2])
