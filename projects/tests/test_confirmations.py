"""One confirmation window (release 1.6, static/js/confirm.js and templates/includes/confirm_dialog.html), asked
before the actions that are final or tell people: every change of a task's status (task page, My tasks, the board,
the edit form; the blocking and send-back dialogs ask by themselves), a project's status or manager changed in its
edit form, restoring, closing a ticket, removing someone from a team, giving or taking the manager role, and deleting
a comment or a file. Not before reordering cards, comments, uploads, the other changes of the edit forms, or a new
task or project. The window is JavaScript: these tests check that each button asks, and that no page uses another
way."""

import html
import re
from pathlib import Path

from django.conf import settings

from accounts.models import User
from projects.archive import archive_task
from projects.models import ProjectMember, Task, Ticket

from .base import TeamTestCase


def tag(page, start):
    """The whole opening tag that begins with `start` (like '<select name="status"'), its entities decoded."""
    begin = page.index(start)
    return html.unescape(page[begin:page.index(">", begin) + 1])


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

    def test_every_status_button_of_the_task_page_asks(self):
        page = self.html(self.sara, f"/tasks/{self.task.pk}/")
        start = page.index('action="/tasks/')
        buttons = page[start:page.index("</form>", start)]
        self.assertIn('value="in_progress" class="btn" data-confirm="Change the status of “Install the firewall” to '
                      '“In progress”?" data-confirm-yes="Yes, change"', buttons)
        self.assertIn('value="awaiting_approval" class="btn" data-confirm="Ask a manager to approve “Install the '
                      'firewall”?"', buttons)
        sent = re.findall(r'<button type="submit" name="status"[^>]*>', buttons)
        self.assertEqual(len(sent), 2)  # In progress, Ask for approval: To do is the status, Blocked opens its dialog
        self.assertTrue(all("data-confirm=" in button for button in sent))
        # The manager approves (release 1.6, approval in every project): his Done asks, on the task page and My tasks
        Task.objects.filter(pk=self.task.pk).update(assignee=self.omar)
        self.assertIn('value="done" class="btn" data-confirm="Mark “Install the firewall” as done?"',
                      self.html(self.omar, f"/tasks/{self.task.pk}/"))
        self.assertIn('data-confirm="Mark “Install the firewall” as done?"', self.html(self.omar, "/my-tasks/"))
        Task.objects.filter(pk=self.task.pk).update(status="done")  # back to To do asks too
        page = self.html(self.omar, f"/tasks/{self.task.pk}/")
        self.assertIn('value="todo" class="btn" data-confirm="Change the status of “Install the firewall” to “To do”?"',
                      page)

    def test_approve_and_ask_for_approval_ask(self):
        question = 'data-confirm="Ask a manager to approve “Install the firewall”?" data-confirm-yes="Yes, ask"'
        self.assertIn(question, self.html(self.sara, f"/tasks/{self.task.pk}/"))
        self.assertIn(question, self.html(self.sara, "/my-tasks/"))
        Task.objects.filter(pk=self.task.pk).update(status="awaiting_approval")
        self.assertIn("Approve “Install the firewall”? It becomes Done.", self.html(self.omar, f"/tasks/{self.task.pk}/"))

    def test_the_board_asks_before_a_card_changes_column(self):
        page = self.html(self.omar, f"/projects/{self.project.pk}/board/")
        columns = {status: html.unescape(attributes) for status, attributes in
                   re.findall(r'<div class="board-list[^"]*" data-status="(\w+)"([^>]*)>', page)}
        self.assertEqual(set(columns), {"todo", "in_progress", "awaiting_approval", "blocked", "done"})
        self.assertIn('data-confirm="Change this task\'s status to “To do”?" data-confirm-yes="Yes, change"',
                      columns["todo"])
        self.assertIn("“In progress”?", columns["in_progress"])
        self.assertIn('data-confirm="Ask a manager to approve this task?" data-confirm-yes="Yes, ask"',
                      columns["awaiting_approval"])
        self.assertIn('data-confirm="Mark this task as done?" data-confirm-yes="Yes, it is done"', columns["done"])
        self.assertNotIn("data-confirm", columns["blocked"])  # its dialog asks why
        self.assertIn("confirmAction(event.to.dataset.confirm, event.to.dataset.confirmYes)", page)
        self.assertIn("if (ok) sendMove(event, \"\"); else putBack(event);", page)

    def test_the_task_form_asks_when_the_status_was_changed(self):
        select = tag(self.html(self.omar, f"/tasks/{self.task.pk}/edit/"), '<select name="status"')
        self.assertIn('data-initial="todo"', select)
        self.assertIn('data-confirm-change="Change this task\'s status to “{new}”?"', select)
        self.assertIn('data-confirm-yes="Yes, change"', select)
        new_task = self.html(self.omar, f"/projects/{self.project.pk}/tasks/new/")  # a new task changes nothing
        self.assertNotIn("data-confirm-change", new_task)

    def test_the_project_form_asks_when_the_status_or_the_manager_was_changed(self):
        page = self.html(self.amina, f"/projects/{self.project.pk}/edit/")
        status = tag(page, '<select name="status"')
        self.assertIn('data-initial="in_progress"', status)
        self.assertIn('data-confirm-change="Change the project\'s status to “{new}”?"', status)
        manager = tag(page, '<select name="manager"')
        self.assertIn(f'data-initial="{self.omar.pk}"', manager)
        self.assertIn("data-confirm-change=\"Change the project's manager? The current manager stays in the team, as a "
                      "member.\"", manager)
        self.assertNotIn("data-confirm", tag(page, '<form method="post" class="card"'))  # only the changed fields ask
        # The manager (who can't change the manager) is still asked about the status
        page = self.html(self.omar, f"/projects/{self.project.pk}/edit/")
        self.assertIn("data-confirm-change", tag(page, '<select name="status"'))
        self.assertNotIn("data-confirm-change", self.html(self.amina, "/projects/new/"))

    def test_the_window_asks_about_each_changed_field(self):
        script = (Path(settings.BASE_DIR) / "static" / "js" / "confirm.js").read_text(encoding="utf-8")
        self.assertIn('form.querySelectorAll("[data-confirm-change]")', script)
        self.assertIn('String(field.value) === String(field.dataset.initial)', script)  # unchanged: no question
        self.assertIn('.replace("{new}", ', script)
        self.assertIn('questions.join("\\n")', script)
        self.assertIn("#confirm-text { white-space: pre-line; }",
                      (Path(settings.BASE_DIR) / "static" / "css" / "theme.css").read_text(encoding="utf-8"))

    def test_restore_close_and_team_ask(self):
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

    def test_in_french_and_arabic(self):
        for language, done, change, form in (
                ("fr", "Marquer « Install the firewall » comme terminée ?",
                 "Changer le statut de « Install the firewall » en « En cours » ?",
                 "Changer le statut de cette tâche en « {new} » ?"),
                ("ar", "تحديد «Install the firewall» كمنجزة؟",
                 "تغيير حالة «Install the firewall» إلى «قيد التنفيذ»؟",
                 "تغيير حالة هذه المهمة إلى «{new}»؟")):
            with self.subTest(language=language):
                User.objects.filter(pk__in=[self.sara.pk, self.omar.pk]).update(language=language)
                page = self.html(self.omar, f"/tasks/{self.task.pk}/")  # the manager: Done (he approves)
                self.assertIn(done, page)
                self.assertIn(change, page)
                self.assertIn(form, tag(self.html(self.omar, f"/tasks/{self.task.pk}/edit/"), '<select name="status"'))
