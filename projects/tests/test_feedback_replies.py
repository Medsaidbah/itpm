"""Feedback, release 1.6: a visible button on every page, a file (a screenshot) with the rule of task files, the
admins told in their bell, an admin's reply, and "My feedback", where the author reads whether it was read and the
reply (bell and email). Feedback sent without a name gets no reply: nobody would read it."""

import shutil
import tempfile
from unittest import mock

from django.conf import settings
from django.core import mail
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings

from accounts.models import Feedback, User
from projects.models import Notification

from .base import TeamTestCase


@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class FeedbackReplyTests(TeamTestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        User.objects.update(language="en")
        cls.zara = User.objects.create_user("zara", "zara@example.com", first_name="Zara", role=User.Role.ADMIN)

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(settings.MEDIA_ROOT, ignore_errors=True)

    def setUp(self):
        cache.clear()  # (the limit of remarks per hour)

    def send(self, person, **extra):
        self.login(person)
        return self.client.post("/feedback/", {"rating": "4", "kind": "idea", "message": "Add a calendar", **extra})

    def test_a_visible_button_on_every_page(self):
        self.login(self.sara)
        for address in ("/", "/projects/", f"/tasks/{self.task.pk}/"):
            self.assertContains(self.client.get(address), 'id="feedback-button"')

    def test_a_screenshot_and_the_admins_bell(self):
        self.send(self.sara, file=SimpleUploadedFile("screen.png", b"not really a png"))
        note = Feedback.objects.get()
        self.assertEqual(note.filename, "screen.png")
        self.assertEqual({n.recipient for n in Notification.objects.filter(kind="feedback_new")}, {self.amina, self.zara})
        self.login(self.amina)
        self.assertContains(self.client.get("/notifications/"), "New feedback: 4 of 5 stars.")
        note_pk = Notification.objects.filter(recipient=self.amina).get().pk
        self.assertRedirects(self.client.get(f"/notifications/{note_pk}/"), "/administration/feedback/")
        response = self.client.get(f"/feedback/{note.pk}/file/")
        self.assertIn("attachment", response["Content-Disposition"])
        b"".join(response.streaming_content)
        self.login(self.omar)
        self.assertEqual(self.client.get(f"/feedback/{note.pk}/file/").status_code, 404)

    def test_the_file_follows_the_rule(self):
        with mock.patch("projects.forms.MAX_UPLOAD_MB", 0):
            self.assertContains(self.send(self.sara, file=SimpleUploadedFile("big.zip", b"1234")), "too big")
        self.assertFalse(Feedback.objects.exists())

    def test_an_admin_replies_and_the_author_reads_it(self):
        self.send(self.sara)
        note = Feedback.objects.get()
        self.login(self.amina)
        self.assertContains(self.client.get("/administration/feedback/"), f'/administration/feedback/{note.pk}/reply/')
        self.client.post(f"/administration/feedback/{note.pk}/reply/", {"reply": "  Planned for next month  "})
        note.refresh_from_db()
        self.assertEqual((note.reply, note.replied_by, note.state), ("Planned for next month", self.amina, "answered"))
        self.assertIsNotNone(note.reviewed_at)  # replying marks it read
        self.assertEqual(Notification.objects.get(kind="feedback_reply").recipient, self.sara)
        email = next(email for email in mail.outbox if email.to == ["sara@example.com"])
        self.assertEqual(email.subject, "A reply to your feedback")
        self.assertIn("Planned for next month", email.body)
        self.login(self.sara)
        page = self.client.get("/feedback/mine/")
        self.assertContains(page, "Planned for next month")
        self.assertContains(page, ">Answered</span>")
        note_pk = Notification.objects.get(kind="feedback_reply").pk
        self.assertRedirects(self.client.get(f"/notifications/{note_pk}/"), "/feedback/mine/")

    def test_no_reply_without_a_name_and_only_admins_reply(self):
        self.send(self.sara, anonymous="on")
        note = Feedback.objects.get()
        self.assertIsNone(note.author)
        self.login(self.amina)
        self.assertNotContains(self.client.get("/administration/feedback/"), f"/feedback/{note.pk}/reply/")
        self.client.post(f"/administration/feedback/{note.pk}/reply/", {"reply": "Thanks"})
        self.assertEqual(Feedback.objects.get().reply, "")
        self.login(self.sara)
        self.assertNotContains(self.client.get("/feedback/mine/"), "Add a calendar")  # not hers by name
        self.assertEqual(self.client.post(f"/administration/feedback/{note.pk}/reply/", {"reply": "x"}).status_code, 403)

    def test_each_person_sees_only_their_own(self):
        self.send(self.sara)
        cache.clear()
        self.send(self.omar, message="Omar's idea")
        self.login(self.sara)
        page = self.client.get("/feedback/mine/").content.decode()
        self.assertIn("Add a calendar", page)
        self.assertNotIn("Omar's idea", page)

    def test_in_french_and_arabic(self):
        self.send(self.sara)
        for language, words in (("fr", ("Mes avis", "Avis")), ("ar", ("آرائي", "الآراء"))):
            with self.subTest(language=language):
                User.objects.filter(pk=self.sara.pk).update(language=language)
                self.login(self.sara)
                self.assertContains(self.client.get("/feedback/mine/"), words[0])
                self.assertContains(self.client.get("/"), words[1])
