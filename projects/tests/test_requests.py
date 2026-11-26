"""Requests (release 1.6, projects/work_requests.py): every active account except executives sends them; the person
who sent one sees only its status; admins sort them in one queue (accept into a task, decline with a reason);
executives read the queue."""

import shutil
import tempfile
from unittest import mock

from django.conf import settings
from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings

from accounts.models import User
from projects.models import Notification, Task, WorkRequest
from projects.work_requests import OPEN_REQUESTS_LIMIT

from .base import TeamTestCase


@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class RequestTestCase(TeamTestCase):
    """Sara and Karim send requests; Amina (admin) sorts them; Eva is an executive; Zara is a second admin."""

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

    def send(self, person, title="A new laptop", **extra):
        self.login(person)
        return self.client.post("/requests/new/", {"title": title, "description": "Mine is broken", **extra})

    def mine(self, person):
        self.login(person)
        return [r.title for r in self.client.get("/requests/").context["work_requests"]]


class SendingTests(RequestTestCase):
    def test_a_person_sends_a_request_and_the_admins_are_told(self):
        upload = SimpleUploadedFile("quote.pdf", b"%PDF-1.4 quote")
        response = self.send(self.sara, file=upload)
        work_request = WorkRequest.objects.get()
        self.assertRedirects(response, f"/requests/{work_request.pk}/")
        self.assertEqual((work_request.submitted_by, work_request.status, work_request.shown_status_label),
                         (self.sara, "new", "New"))
        self.assertEqual(work_request.filename, "quote.pdf")
        notes = Notification.objects.filter(kind="request_new")
        self.assertEqual({note.recipient for note in notes}, {self.amina, self.zara})
        self.assertEqual(sorted(email.to[0] for email in mail.outbox), ["amina@example.com", "zara@example.com"])
        self.assertEqual(mail.outbox[0].subject, "New request: A new laptop")
        self.assertEqual(work_request.history.count(), 1)

    def test_an_admin_sending_one_isnt_told_of_their_own(self):
        self.send(self.amina, title="Mine")
        self.assertEqual([n.recipient for n in Notification.objects.filter(kind="request_new")], [self.zara])

    def test_an_executive_cant_send(self):
        self.login(self.eva)
        self.assertEqual(self.client.get("/requests/new/").status_code, 403)
        self.assertEqual(self.send(self.eva).status_code, 403)
        self.assertFalse(WorkRequest.objects.exists())
        self.assertNotContains(self.client.get("/"), 'href="/requests/"')
        self.login(self.sara)
        self.assertContains(self.client.get("/"), 'href="/requests/"')

    def test_a_title_is_needed(self):
        response = self.send(self.sara, title="  ")
        self.assertContains(response, "Say in a few words what you need.")
        self.assertFalse(WorkRequest.objects.exists())

    def test_the_file_follows_the_rule_of_task_files(self):
        with mock.patch("projects.forms.MAX_UPLOAD_MB", 0):
            response = self.send(self.sara, file=SimpleUploadedFile("big.zip", b"1234"))
        self.assertContains(response, "This file is too big")
        self.assertFalse(WorkRequest.objects.exists())
        self.send(self.sara, file=SimpleUploadedFile("notes.docx", b"any kind of file"))
        self.assertEqual(WorkRequest.objects.get().filename, "notes.docx")

    def test_at_most_ten_waiting_per_person(self):
        self.assertEqual(OPEN_REQUESTS_LIMIT, 10)
        for number in range(OPEN_REQUESTS_LIMIT):
            WorkRequest.objects.create(title=f"Old {number}", submitted_by=self.sara)
        self.login(self.sara)
        self.assertContains(self.client.get("/requests/new/"), "You already have 10 requests waiting")
        self.send(self.sara, title="One too many")
        self.assertFalse(WorkRequest.objects.filter(title="One too many").exists())
        WorkRequest.objects.filter(title="Old 0").update(status="declined")  # sorted: no longer waiting
        self.send(self.sara, title="Now it fits")
        self.assertTrue(WorkRequest.objects.filter(title="Now it fits").exists())
        self.send(self.karim, title="Karim has his own count")
        self.assertTrue(WorkRequest.objects.filter(title="Karim has his own count").exists())


class SeeingTests(RequestTestCase):
    def setUp(self):
        self.saras = WorkRequest.objects.create(title="Sara's screen", submitted_by=self.sara,
                                                file=SimpleUploadedFile("photo.png", b"not really a png"))
        self.karims = WorkRequest.objects.create(title="Karim's mouse", submitted_by=self.karim)

    def test_each_person_sees_only_their_own(self):
        self.assertEqual(self.mine(self.sara), ["Sara's screen"])
        self.assertEqual(self.mine(self.karim), ["Karim's mouse"])
        self.login(self.sara)
        self.assertEqual(self.client.get(f"/requests/{self.karims.pk}/").status_code, 404)
        self.assertEqual(self.client.get(f"/requests/{self.saras.pk}/").status_code, 200)

    def test_admins_and_executives_open_every_request_and_its_file(self):
        for person in (self.amina, self.eva, self.sara):
            with self.subTest(person=person.username):
                self.login(person)
                self.assertEqual(self.client.get(f"/requests/{self.saras.pk}/").status_code, 200)
                response = self.client.get(f"/requests/{self.saras.pk}/file/")
                self.assertEqual(response.status_code, 200)
                self.assertIn("attachment", response["Content-Disposition"])  # always a download
                b"".join(response.streaming_content)
        for person in (self.karim, self.omar):
            with self.subTest(person=person.username):
                self.login(person)
                self.assertEqual(self.client.get(f"/requests/{self.saras.pk}/file/").status_code, 404)

    def test_the_status_the_person_sees(self):
        task = Task.objects.create(project=self.project, title="Change the screen")
        cases = [({"status": "new"}, "New"), ({"status": "declined", "decline_reason": "No budget"}, "Declined"),
                 ({"status": "accepted", "task": task}, "Accepted")]
        for fields, label in cases:
            with self.subTest(label=label):
                WorkRequest.objects.filter(pk=self.saras.pk).update(**fields)
                self.login(self.sara)
                page = self.client.get(f"/requests/{self.saras.pk}/").content.decode()
                self.assertIn(f">{label}</span>", page)
                self.assertNotIn("Change the screen", page)  # never the task itself
        Task.objects.filter(pk=task.pk).update(status="done", completed_at="2026-11-20T10:00:00Z")
        self.assertEqual(WorkRequest.objects.get(pk=self.saras.pk).shown_status_label, "Done")
        WorkRequest.objects.filter(pk=self.saras.pk).update(status="declined")
        self.assertIn("No budget", self.client.get(f"/requests/{self.saras.pk}/").content.decode())

    def test_a_deleted_account_leaves_its_requests(self):
        lone = User.objects.create_user("lone")
        work_request = WorkRequest.objects.create(title="From someone gone", submitted_by=lone)
        lone.delete()
        self.assertIsNone(WorkRequest.objects.get(pk=work_request.pk).submitted_by)

    def test_the_bell_in_three_languages(self):
        Notification.objects.create(recipient=self.amina, kind="request_new", work_request=self.saras, actor=self.sara)
        for language, text in (("en", "sent the request"), ("fr", "a envoyé la demande"), ("ar", "الطلب")):
            with self.subTest(language=language):
                User.objects.filter(pk=self.amina.pk).update(language=language)
                self.login(self.amina)
                self.assertContains(self.client.get("/notifications/"), text)
        note = Notification.objects.get()
        self.assertRedirects(self.client.get(f"/notifications/{note.pk}/"), f"/requests/{self.saras.pk}/")

    def test_the_pages_in_french_and_arabic(self):
        for language, title in (("fr", "Mes demandes"), ("ar", "طلباتي")):
            with self.subTest(language=language):
                User.objects.filter(pk=self.sara.pk).update(language=language)
                self.login(self.sara)
                for address in ("/requests/", "/requests/new/", f"/requests/{self.saras.pk}/"):
                    self.assertContains(self.client.get(address), title)
