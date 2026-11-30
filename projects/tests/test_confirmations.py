"""One confirmation window (release 1.6, static/js/confirm.js and templates/includes/confirm_dialog.html), asked only
before the actions that are final or tell people: Done and Approve (task page, My tasks, dropping on Done on the board),
restoring, closing a ticket, removing someone from a team, giving or taking the manager role, changing a project's
manager, and deleting a comment or a file. Not before To do / In progress, reordering cards, comments, uploads or the
edit forms. The window is JavaScript: these tests check that each button asks, and that no page uses another way."""

from pathlib import Path

from django.conf import settings

from accounts.models import User
from projects.archive import archive_task
from projects.models import Project, ProjectMember, Task, Ticket

from .base import TeamTestCase


class ConfirmationTests(TeamTestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        User.objects.update(language="en")

    def html(self, person, address):
        self.login(person)
        return self.client.get(address).content.decode()

    def test_one_window_on_every_page_and_no_other_way(self):
        self.assertIn('id="confirm-dialog"', self.html(self.sara, "/"))
        self.assertTrue((Path(settings.BASE_DIR) / "static" / "js" / "confirm.js").exists())
        for path in (Path(settings.BASE_DIR) / "templates").rglob("*.html"):
            with self.subTest(template=path.name):
                self.assertNotIn("return confirm(", path.read_text(encoding="utf-8"))

    def test_done_asks_and_the_other_statuses_dont(self):
        html = self.html(self.sara, f"/tasks/{self.task.pk}/")
        start = html.index('action="/tasks/')
        buttons = html[start:html.index("</form>", start)]
        self.assertIn('value="done" class="btn" data-confirm="Mark “Install the firewall” as done?"', buttons)
        self.assertEqual(buttons.count("data-confirm="), 1)  # not To do, In progress (Blocked has its own dialog)
        self.assertIn('data-confirm="Mark “Install the firewall” as done?"', self.html(self.sara, "/my-tasks/"))

    def test_approve_asks(self):
        Project.objects.filter(pk=self.project.pk).update(requires_approval=True)
        Task.objects.filter(pk=self.task.pk).update(status="awaiting_approval")
        self.assertIn("Approve “Install the firewall”? It becomes Done.", self.html(self.omar, f"/tasks/{self.task.pk}/"))

    def test_the_board_asks_before_done(self):
        html = self.html(self.omar, f"/projects/{self.project.pk}/board/")
        self.assertIn('data-confirm-done="Mark this task as done?"', html)
        self.assertIn("confirmAction(board.dataset.confirmDone", html)

    def test_restore_close_team_and_manager_ask(self):
        old = Task.objects.create(project=self.project, title="Old", assignee=self.sara)
        archive_task(old, by=self.omar)
        self.assertIn("Restore it? It comes back in the lists", self.html(self.omar, f"/tasks/{old.pk}/"))
        self.assertIn("Restore it? It comes back in the lists", self.html(self.omar, f"/projects/{self.project.pk}/"))
        ticket = Ticket.objects.create(title="A printer", opened_by=self.sara)
        self.assertIn('data-confirm="Close this ticket?"', self.html(self.sara, f"/tickets/{ticket.pk}/"))
        lina = User.objects.create_user("lina", first_name="Lina", language="en")
        ProjectMember.objects.create(project=self.project, user=lina)
        page = self.html(self.omar, f"/projects/{self.project.pk}/")
        self.assertIn('data-confirm="Remove Lina from the team?"', page)
        self.assertIn('data-confirm="Make Lina a co-manager?', page)
        form = self.html(self.amina, f"/projects/{self.project.pk}/edit/")
        self.assertIn('data-confirm-if-changed="manager"', form)
        self.assertIn(f'data-initial="{self.omar.pk}"', form)

    def test_in_french_and_arabic(self):
        for language, text in (("fr", "Marquer « Install the firewall » comme terminée ?"),
                               ("ar", "تحديد «Install the firewall» كمنجزة؟")):
            with self.subTest(language=language):
                User.objects.filter(pk=self.sara.pk).update(language=language)
                self.assertIn(text, self.html(self.sara, f"/tasks/{self.task.pk}/"))
