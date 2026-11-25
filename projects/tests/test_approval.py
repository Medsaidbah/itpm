"""Manager approval before a task is done (release 1.6, projects/approval.py), an option of each project.

With the option off, everything is as before, on every path. With it on: the task's person asks for approval
("Awaiting approval"), and a manager, a co-manager or an admin approves it (Done) or sends it back with a reason
(In progress, the reason in the comments). Nobody else sets Done. The executive reads, and changes nothing."""

import io
from datetime import timedelta

from django.core import mail
from django.utils import timezone
from openpyxl import load_workbook

from accounts.models import User
from projects.approval import awaiting_since
from projects.contributions import figures_for
from projects.models import Comment, Notification, Project, ProjectMember, Task
from projects.status import StatusRefused, change_status

from .base import TeamTestCase, days_from_today
from .test_blocking import form_data

AWAITING = "awaiting_approval"


def escaped(text):
    """A message as the page writes it (the apostrophes are escaped in HTML)."""
    return text.replace("'", "&#x27;")


class ApprovalTestCase(TeamTestCase):
    """Firewall (Omar manages it): Sara has the task, Lina is a co-manager, Nadia an ordinary member, Eva an
    executive. Amina is an admin; Karim is outside the project."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.lina = User.objects.create_user("lina", "lina@example.com", first_name="Lina")
        cls.nadia = User.objects.create_user("nadia", "nadia@example.com", first_name="Nadia")
        cls.eva = User.objects.create_user("eva", "eva@example.com", first_name="Eva", role=User.Role.EXECUTIVE)
        ProjectMember.objects.create(project=cls.project, user=cls.lina, is_manager=True)
        ProjectMember.objects.create(project=cls.project, user=cls.nadia)
        User.objects.update(language="en")  # the emails in English (people who haven't chosen get French)

    def approval(self, on=True):
        Project.objects.filter(pk=self.project.pk).update(requires_approval=on)

    def status(self, task=None):
        return Task.objects.get(pk=(task or self.task).pk).status

    def put(self, status, task=None, by=None):
        """Sets a status the way the app does (change_status), for the start of a test."""
        task = Task.objects.get(pk=(task or self.task).pk)
        change_status(task, status, by=by or self.omar, reason="Because", sent_back_reason="Because")
        return task

    def ask(self, person=None, **extra):
        self.login(person or self.sara)
        return self.client.post(f"/tasks/{self.task.pk}/status/", {"status": AWAITING, **extra})

    def page(self, person, task=None):
        self.login(person)
        return self.client.get(f"/tasks/{(task or self.task).pk}/").content.decode()

    def buttons(self, html):
        """The status buttons of the task's page (their form)."""
        start = html.index('/status/"')
        return html[start:html.index("</form>", start)]


class OptionOffTests(ApprovalTestCase):
    """The option is off (every existing project): nothing changes for anyone."""

    def test_the_task_page_has_the_same_buttons(self):
        part = self.buttons(self.page(self.sara))
        for label in ("To do", "In progress", "Blocked", "Done"):
            self.assertIn(label, part)
        self.assertNotIn("Ask for approval", part)
        self.assertNotIn("Awaiting approval", part)
        self.assertNotIn('id="approval-note"', self.page(self.sara))

    def test_the_person_sets_done_on_every_path(self):
        self.login(self.sara)
        self.client.post(f"/tasks/{self.task.pk}/status/", {"status": "done"})
        self.assertEqual(self.status(), "done")
        self.put("todo")
        self.client.post(f"/tasks/{self.task.pk}/status/", {"status": "done", "next": "/my-tasks/"})  # My tasks
        self.assertEqual(self.status(), "done")
        self.put("todo")
        response = self.client.post(f"/tasks/{self.task.pk}/move/", {"status": "done", "order": [self.task.pk]})
        self.assertEqual((response.status_code, self.status()), (200, "done"))

    def test_awaiting_approval_is_refused_on_every_path(self):
        message = "This project doesn't ask for approval before a task is done."
        shown = escaped(message)
        response = self.ask()
        self.assertEqual(self.status(), "todo")
        self.assertContains(self.client.get(response.url), shown)
        response = self.client.post(f"/tasks/{self.task.pk}/move/", {"status": AWAITING, "order": [self.task.pk]})
        self.assertEqual((response.status_code, response.json()["error"]), (400, message))
        self.login(self.omar)
        response = self.client.post(f"/tasks/{self.task.pk}/edit/", self.task_form_data(status=AWAITING))
        self.assertEqual(response.status_code, 200)  # the form again: the status isn't one of its choices
        self.assertEqual(self.status(), "todo")
        self.login(self.amina)
        url = f"/admin/projects/task/{self.task.pk}/change/"
        response = self.client.post(url, form_data(self.client.get(url), status=[AWAITING]))
        self.assertContains(response, shown)
        self.assertEqual(self.status(), "todo")

    def test_the_board_my_tasks_the_form_and_the_report_look_the_same(self):
        self.login(self.sara)
        board = self.client.get(f"/projects/{self.project.pk}/board/").content.decode()
        self.assertEqual(board.count('class="board-column"'), 4)
        self.assertNotIn(AWAITING, board)
        my_tasks = self.client.get("/my-tasks/").content.decode()
        self.assertIn('value="done"', my_tasks)
        self.assertNotIn("Ask for approval", my_tasks)
        self.login(self.omar)
        form = self.client.get(f"/tasks/{self.task.pk}/edit/").content.decode()
        self.assertNotIn(f'value="{AWAITING}"', form)
        self.assertNotContains(self.client.get(f"/projects/{self.project.pk}/report/"), "Awaiting approval")
        self.assertNotContains(self.client.get(f"/projects/{self.project.pk}/"), 'id="approval"')

    def test_finishing_the_last_subtask_leaves_the_main_task_as_it_is(self):
        sub = Task.objects.create(project=self.project, parent=self.task, title="Cables", assignee=self.sara)
        self.login(self.sara)
        self.client.post(f"/tasks/{sub.pk}/status/", {"status": "done"})
        self.assertEqual((self.status(sub), self.status()), ("done", "todo"))


class AskForApprovalTests(ApprovalTestCase):
    def setUp(self):
        self.approval()

    def test_the_person_sees_ask_for_approval_instead_of_done(self):
        part = self.buttons(self.page(self.sara))
        self.assertIn(f'value="{AWAITING}"', part)
        self.assertIn("Ask for approval", part)
        self.assertNotIn('value="done"', part)
        self.assertIn('id="approval-note"', self.page(self.sara))

    def test_done_is_refused_to_the_person_on_every_path_and_nothing_changes(self):
        message = "In this project, a manager approves a task before it is done: ask for approval instead."
        self.login(self.sara)
        for data in ({"status": "done"}, {"status": "done", "next": "/my-tasks/"}):
            response = self.client.post(f"/tasks/{self.task.pk}/status/", data)
            self.assertEqual(self.status(), "todo")
            self.assertContains(self.client.get(response.url), message)
        response = self.client.post(f"/tasks/{self.task.pk}/move/", {"status": "done", "order": [self.task.pk]})
        self.assertEqual((response.status_code, response.json()["error"], self.status()), (400, message, "todo"))
        self.assertFalse(Notification.objects.exists())

    def test_asking_tells_the_manager_and_the_co_managers(self):
        response = self.ask()
        self.assertEqual(self.status(), AWAITING)
        self.assertContains(self.client.get(response.url), "is now Awaiting approval")
        notes = Notification.objects.filter(kind="approval_asked", task=self.task)
        self.assertEqual({note.recipient for note in notes}, {self.omar, self.lina})  # not Amina, not Sara
        self.assertEqual({note.actor for note in notes}, {self.sara})
        self.assertEqual(sorted(email.to[0] for email in mail.outbox), ["lina@example.com", "omar@example.com"])
        self.assertEqual(mail.outbox[0].subject, "Approval asked: Install the firewall")
        self.assertIn("asks for your approval", mail.outbox[0].body)

    def test_the_emails_follow_the_a_task_is_given_to_me_choice(self):
        User.objects.filter(pk=self.omar.pk).update(email_assigned=False)
        self.ask()
        self.assertEqual([email.to for email in mail.outbox], [["lina@example.com"]])
        self.assertEqual(Notification.objects.filter(kind="approval_asked").count(), 2)  # the bell all the same

    def test_from_my_tasks_and_the_board(self):
        self.login(self.sara)
        my_tasks = self.client.get("/my-tasks/").content.decode()
        self.assertIn(f'value="{AWAITING}"', my_tasks)
        self.assertNotIn('value="done"', my_tasks)
        self.client.post(f"/tasks/{self.task.pk}/status/", {"status": AWAITING, "next": "/my-tasks/"})
        self.assertEqual(self.status(), AWAITING)
        self.assertNotIn(f'name="status" value="{AWAITING}"', self.client.get("/my-tasks/").content.decode())

        other = Task.objects.create(project=self.project, title="Second", assignee=self.sara)
        response = self.client.post(f"/tasks/{other.pk}/move/", {"status": AWAITING, "order": [other.pk]})
        self.assertEqual((response.status_code, self.status(other)), (200, AWAITING))

    def test_a_member_who_doesnt_have_the_task_cant_ask(self):
        self.assertEqual(self.ask(self.nadia).status_code, 403)
        self.assertEqual(self.status(), "todo")

    def test_waiting_tasks_are_settled_by_approvers_only(self):
        self.put(AWAITING, by=self.sara)
        part = self.buttons(self.page(self.sara))
        self.assertNotIn('name="status"', part)  # only the current status, no button
        self.assertIn("A manager of the project approves it", self.page(self.sara))
        self.login(self.sara)
        for status in ("done", "in_progress", "todo"):
            with self.subTest(status=status):
                self.client.post(f"/tasks/{self.task.pk}/status/", {"status": status, "sent_back_reason": "x"})
                self.assertEqual(self.status(), AWAITING)
        board = self.client.get(f"/projects/{self.project.pk}/board/").content.decode()
        card = board[board.index(f'data-id="{self.task.pk}"') - 120:board.index(f'data-id="{self.task.pk}"')]
        self.assertIn("locked", card)
        self.assertEqual(self.client.post(f"/tasks/{self.task.pk}/move/", {"status": "done"}).status_code, 400)
        self.assertEqual(self.status(), AWAITING)


class ApproveAndSendBackTests(ApprovalTestCase):
    def setUp(self):
        self.approval()
        self.put(AWAITING, by=self.sara)
        mail.outbox.clear()

    def test_the_buttons_of_the_approvers(self):
        for person in (self.omar, self.lina, self.amina):
            with self.subTest(person=person.username):
                html = self.page(person)
                part = self.buttons(html)
                self.assertIn('value="done"', part)
                self.assertIn("Approve", part)
                self.assertIn('data-bs-target="#send-back-dialog"', part)
                self.assertIn('id="send-back-dialog"', html)
                self.assertNotIn('data-bs-target="#block-dialog"', part)  # a waiting task can't be blocked

    def test_the_manager_approves(self):
        waiting = Task.objects.create(project=self.project, title="After it", assignee=self.nadia)
        waiting.depends_on.add(self.task)
        self.login(self.omar)
        self.client.post(f"/tasks/{self.task.pk}/status/", {"status": "done"})
        self.assertEqual(self.status(), "done")
        note = Notification.objects.get(kind="approved")
        self.assertEqual((note.recipient, note.actor), (self.sara, self.omar))
        self.assertTrue(Notification.objects.filter(kind="unblocked", recipient=self.nadia).exists())  # as before
        subjects = {email.to[0]: email.subject for email in mail.outbox}
        self.assertEqual(subjects["sara@example.com"], "Task approved: Install the firewall")

    def test_a_co_manager_sends_back_with_a_reason(self):
        self.login(self.lina)
        for reason in ("", "   "):
            response = self.client.post(f"/tasks/{self.task.pk}/status/", {"status": "in_progress",
                                                                            "sent_back_reason": reason})
            self.assertContains(self.client.get(response.url), "Say why the task is sent back.")
            self.assertEqual(self.status(), AWAITING)
        self.client.post(f"/tasks/{self.task.pk}/status/", {"status": "in_progress",
                                                            "sent_back_reason": " The labels are missing "})
        self.assertEqual(self.status(), "in_progress")
        comment = Comment.objects.get(task=self.task)
        self.assertEqual((comment.author, comment.sent_back_reason), (self.lina, "The labels are missing"))
        self.assertContains(self.client.get(f"/tasks/{self.task.pk}/"), "Reason for sending back")
        note = Notification.objects.get(kind="sent_back")
        self.assertEqual((note.recipient, note.actor), (self.sara, self.lina))
        email, = mail.outbox
        self.assertEqual(email.subject, "Task sent back: Install the firewall")
        self.assertIn("The labels are missing", email.body)

    def test_an_admin_approves_in_the_admin_panel(self):
        self.login(self.amina)
        url = f"/admin/projects/task/{self.task.pk}/change/"
        self.client.post(url, form_data(self.client.get(url), status=["done"]))
        self.assertEqual(self.status(), "done")

    def test_the_admin_panel_tells_people_like_the_app(self):
        # Release 1.6 clean-up: the same notifications, from change_status, on the admin panel's paths
        waiting = Task.objects.create(project=self.project, title="After it", assignee=self.nadia)
        waiting.depends_on.add(self.task)
        self.login(self.amina)
        url = f"/admin/projects/task/{self.task.pk}/change/"
        self.client.post(url, form_data(self.client.get(url), status=["done"]))
        self.assertEqual(Notification.objects.get(kind="approved").recipient, self.sara)
        self.assertEqual(Notification.objects.get(kind="unblocked").recipient, self.nadia)
        other = Task.objects.create(project=self.project, title="Second", assignee=self.sara)
        url = f"/admin/projects/project/{self.project.pk}/change/"
        data = form_data(self.client.get(url))
        row = next(key[:-len("-id")] for key, value in data.items()
                   if key.startswith("tasks-") and key.endswith("-id") and value == str(other.pk))
        self.client.post(url, {**data, f"{row}-status": ["awaiting_approval"]})
        self.assertEqual(Task.objects.get(pk=other.pk).status, "awaiting_approval")
        self.assertEqual({note.recipient for note in Notification.objects.filter(kind="approval_asked", task=other)},
                         {self.omar, self.lina})

    def test_a_waiting_task_cant_be_blocked_or_put_back_to_to_do(self):
        message = "A task awaiting approval can only be approved (Done) or sent back (In progress)."
        self.login(self.omar)
        for status in ("blocked", "todo"):
            with self.subTest(status=status):
                response = self.client.post(f"/tasks/{self.task.pk}/status/",
                                            {"status": status, "blocked_reason": "No rack"})
                self.assertContains(self.client.get(response.url), message)
                response = self.client.post(f"/tasks/{self.task.pk}/move/", {"status": status, "blocked_reason": "x"})
                self.assertEqual(response.json()["error"], message)
                self.assertEqual(self.status(), AWAITING)
        self.assertFalse(Comment.objects.exists())
        self.assertFalse(self.task.blocks.exists())

    def test_sending_back_is_done_on_the_tasks_page_only(self):
        message = "To send the task back, use “Send back” on the task's page: it asks why."
        self.login(self.omar)
        response = self.client.post(f"/tasks/{self.task.pk}/move/", {"status": "in_progress"})
        self.assertEqual(response.json()["error"], message)
        response = self.client.post(f"/tasks/{self.task.pk}/edit/", self.task_form_data(status="in_progress"))
        self.assertContains(response, escaped(message))
        self.assertEqual(self.status(), AWAITING)

    def test_the_board_drop_on_done_approves(self):
        self.login(self.omar)
        board = self.client.get(f"/projects/{self.project.pk}/board/").content.decode()
        self.assertEqual(board.count('class="board-column"'), 5)
        self.assertIn(f'data-status="{AWAITING}"', board)
        response = self.client.post(f"/tasks/{self.task.pk}/move/", {"status": "done", "order": [self.task.pk]})
        self.assertEqual((response.status_code, self.status()), (200, "done"))
        self.assertTrue(Notification.objects.filter(kind="approved").exists())

    def test_the_edit_form_approves(self):
        self.login(self.omar)
        self.client.post(f"/tasks/{self.task.pk}/edit/", self.task_form_data(status="done", title="Renamed"))
        self.assertEqual((self.status(), Task.objects.get(pk=self.task.pk).title), ("done", "Renamed"))

    def test_the_executive_reads_and_changes_nothing(self):
        html = self.page(self.eva)
        self.assertIn("Awaiting approval", html)
        self.assertNotIn('id="send-back-dialog"', html)
        self.login(self.eva)
        for data in ({"status": "done"}, {"status": "in_progress", "sent_back_reason": "No"}):
            self.assertEqual(self.client.post(f"/tasks/{self.task.pk}/status/", data).status_code, 403)
        self.assertEqual(self.client.post(f"/tasks/{self.task.pk}/move/", {"status": "done"}).status_code, 403)
        self.assertEqual(self.status(), AWAITING)
        for address in ("/dashboard/", f"/projects/{self.project.pk}/board/", "/people/overview/",
                        f"/projects/{self.project.pk}/report/", f"/projects/{self.project.pk}/export.xlsx"):
            self.assertEqual(self.client.get(address).status_code, 200, address)

    def test_someone_outside_the_project_gets_nothing(self):
        self.login(self.karim)
        self.assertEqual(self.client.get(f"/tasks/{self.task.pk}/").status_code, 404)
        self.assertEqual(self.client.post(f"/tasks/{self.task.pk}/status/", {"status": "done"}).status_code, 404)


class DoneDateTests(ApprovalTestCase):
    """The task is done when the work was finished: when approval was asked (for the on-time figures)."""

    def setUp(self):
        self.approval()
        self.task.history.update(history_date=timezone.now() - timedelta(days=30))  # created a month ago

    def ask_on(self, when):
        task = self.put(AWAITING, by=self.sara)
        task.history.filter(pk=task.history.latest().pk).update(history_date=when)
        return task

    def test_approved_later_is_done_on_the_day_it_was_asked(self):
        asked = timezone.now() - timedelta(days=3)
        task = self.ask_on(asked)
        task.title = "Renamed while it waits"
        task.save()  # a save while it waits doesn't restart the wait
        self.assertEqual(awaiting_since(task), asked)
        self.put("done")
        self.assertEqual(Task.objects.get(pk=task.pk).completed_at, asked)

    def test_sent_back_then_asked_again_counts_the_last_ask(self):
        self.ask_on(timezone.now() - timedelta(days=5))
        sent_back = self.put("in_progress")  # sent back
        sent_back.history.filter(pk=sent_back.history.latest().pk).update(history_date=timezone.now() - timedelta(days=4))
        again = timezone.now() - timedelta(days=1)
        self.ask_on(again)
        self.put("done")
        self.assertEqual(Task.objects.get(pk=self.task.pk).completed_at, again)

    def test_asked_before_the_due_date_counts_as_on_time(self):
        Task.objects.filter(pk=self.task.pk).update(due_date=days_from_today(-1))
        self.ask_on(timezone.now() - timedelta(days=3))
        self.put("done")  # approved today, after the due date
        figures = figures_for([self.sara.pk])[self.sara.pk]
        self.assertEqual((figures.timed, figures.on_time), (1, 1))

    def test_an_approver_setting_done_directly_is_done_now(self):
        self.put("done")
        completed = Task.objects.get(pk=self.task.pk).completed_at
        self.assertLessEqual(abs((timezone.now() - completed).total_seconds()), 60)


class OtherPathsTests(ApprovalTestCase):
    def setUp(self):
        self.approval()

    def test_a_new_task_cant_be_awaiting_approval(self):
        self.login(self.omar)
        data = self.task_form_data(title="Brand new", status=AWAITING)
        response = self.client.post(f"/projects/{self.project.pk}/tasks/new/", data)
        self.assertContains(response, "A new task can&#x27;t be awaiting approval.")
        self.assertFalse(Task.objects.filter(title="Brand new").exists())
        with self.assertRaises(StatusRefused):
            change_status(Task(project=self.project, title="Direct"), AWAITING, by=self.omar)

    def test_an_approver_creates_a_done_task(self):
        self.login(self.omar)
        self.client.post(f"/projects/{self.project.pk}/tasks/new/", self.task_form_data(title="Done already",
                                                                                        status="done"))
        self.assertEqual(Task.objects.get(title="Done already").status, "done")

    def test_the_form_offers_awaiting_approval(self):
        self.login(self.omar)
        self.assertContains(self.client.get(f"/tasks/{self.task.pk}/edit/"), f'value="{AWAITING}"')

    def test_the_admin_panel_shows_the_reason_instead_of_an_error_page(self):
        self.put(AWAITING, by=self.sara)
        self.login(self.amina)
        message = "A task awaiting approval can only be approved (Done) or sent back (In progress)."
        url = f"/admin/projects/task/{self.task.pk}/change/"
        self.assertContains(self.client.post(url, form_data(self.client.get(url), status=["todo"])), message)
        url = f"/admin/projects/project/{self.project.pk}/change/"
        response = self.client.post(url, form_data(self.client.get(url), **{"tasks-0-status": ["todo"]}))
        self.assertContains(response, message)
        self.assertEqual(self.status(), AWAITING)
        url = "/admin/projects/task/add/"
        response = self.client.post(url, form_data(self.client.get(url), title=["New"], project=[str(self.project.pk)],
                                                   status=[AWAITING], priority=["medium"], weight=["1"],
                                                   position=["0"]))
        self.assertContains(response, "A new task can&#x27;t be awaiting approval.")

    def test_a_revert_that_breaks_the_rules_is_refused_in_the_form(self):
        self.put(AWAITING, by=self.sara)
        old = Task.objects.get(pk=self.task.pk).history.earliest()  # "To do"
        self.login(self.amina)
        url = f"/admin/projects/task/{self.task.pk}/history/{old.history_id}/"
        response = self.client.post(url, form_data(self.client.get(url)))
        self.assertContains(response, "A task awaiting approval can only be approved")
        self.assertEqual(self.status(), AWAITING)

    def test_subtasks_need_approval_too_and_the_main_task_isnt_touched(self):
        sub = Task.objects.create(project=self.project, parent=self.task, title="Cables", assignee=self.sara)
        self.login(self.sara)
        self.client.post(f"/tasks/{sub.pk}/status/", {"status": "done"})
        self.assertEqual(self.status(sub), "todo")
        self.client.post(f"/tasks/{sub.pk}/status/", {"status": AWAITING})
        self.login(self.omar)
        self.client.post(f"/tasks/{sub.pk}/status/", {"status": "done"})
        self.assertEqual((self.status(sub), self.status()), ("done", "todo"))  # the last subtask: main task as it was

    def test_the_comment_marker_cant_be_imitated(self):
        self.login(self.sara)
        self.client.post(f"/tasks/{self.task.pk}/comments/add/", {"body": "[sent back] fake"})
        self.assertFalse(Comment.objects.exists())


class SwitchingTests(ApprovalTestCase):
    def project_data(self, on):
        """What the project form sends (a ticked box is sent, an unticked one isn't)."""
        data = {"name": "Firewall", "status": "in_progress", "priority": "medium", "manager": self.omar.pk,
                "kind": "unspecified"}
        if on:
            data["requires_approval"] = "on"
        return data

    def test_the_manager_and_admins_switch_it_and_a_co_manager_sees_it_locked(self):
        def post(person, on):
            self.login(person)
            self.client.post(f"/projects/{self.project.pk}/edit/", self.project_data(on))
            return Project.objects.get(pk=self.project.pk).requires_approval

        self.assertTrue(post(self.omar, True))
        self.assertTrue(post(self.lina, False))  # locked: what she sends is ignored
        self.login(self.lina)
        self.assertContains(self.client.get(f"/projects/{self.project.pk}/edit/"),
                            "Only the project&#x27;s manager and admins can change this.")
        self.assertFalse(post(self.amina, False))
        self.login(self.nadia)
        self.assertEqual(self.client.get(f"/projects/{self.project.pk}/edit/").status_code, 403)

    def test_the_project_page_and_the_activity_say_so(self):
        self.login(self.omar)
        self.client.post(f"/projects/{self.project.pk}/edit/", self.project_data(True))
        self.assertContains(self.client.get(f"/projects/{self.project.pk}/"), 'id="approval"')
        self.assertContains(self.client.get("/activity/"), "Approval before done")

    def test_switching_off_converts_nothing(self):
        self.approval()
        self.put(AWAITING, by=self.sara)
        self.approval(False)
        self.assertEqual(self.status(), AWAITING)  # still waiting
        self.login(self.omar)
        board = self.client.get(f"/projects/{self.project.pk}/board/").content.decode()
        self.assertIn(f'data-status="{AWAITING}"', board)  # the column stays while a task waits
        self.assertContains(self.client.get(f"/tasks/{self.task.pk}/edit/"), f'value="{AWAITING}"')
        self.login(self.sara)
        self.client.post(f"/tasks/{self.task.pk}/status/", {"status": "done"})
        self.assertEqual(self.status(), AWAITING)  # still settled by an approver
        self.login(self.omar)
        self.client.post(f"/tasks/{self.task.pk}/status/", {"status": "done"})
        self.assertEqual(self.status(), "done")
        other = Task.objects.create(project=self.project, title="Second", assignee=self.sara)
        self.login(self.sara)
        self.client.post(f"/tasks/{other.pk}/status/", {"status": "done"})
        self.assertEqual(self.status(other), "done")  # off again: Done directly


class FiguresTests(ApprovalTestCase):
    """A task awaiting approval is an open task everywhere: not done, late when its due date is past."""

    def setUp(self):
        self.approval()
        Task.objects.filter(pk=self.task.pk).update(due_date=days_from_today(-2))
        self.put(AWAITING, by=self.sara)

    def test_not_done_in_the_progress_and_late_on_the_dashboard(self):
        project = Project.objects.with_task_counts().get(pk=self.project.pk)
        self.assertEqual((project.task_done, project.task_overdue, project.progress), (0, 1, 0))
        self.login(self.amina)
        page = self.client.get("/dashboard/")
        kpis = {kpi["label"]: kpi["value"] for kpi in page.context["kpis"]}
        self.assertEqual((kpis["Open tasks"], kpis["Overdue tasks"]), (1, 1))
        self.assertTrue(Task.objects.get(pk=self.task.pk).is_overdue)

    def test_the_exports_report_and_people_overview(self):
        self.login(self.omar)
        response = self.client.get(f"/projects/{self.project.pk}/export.xlsx")
        workbook = load_workbook(io.BytesIO(response.content))
        values = [cell.value for sheet in workbook.worksheets for row in sheet.iter_rows() for cell in row]
        self.assertIn("Awaiting approval", values)
        self.assertContains(self.client.get(f"/projects/{self.project.pk}/report/"), "Awaiting approval")
        self.login(self.amina)
        self.assertEqual(self.client.get("/people/overview/").status_code, 200)
        figures = figures_for([self.sara.pk])[self.sara.pk]
        self.assertEqual((figures.open, figures.overdue, figures.done_long), (1, 1, 0))

    def test_my_tasks_lists_it_without_a_button(self):
        self.login(self.sara)
        html = self.client.get("/my-tasks/").content.decode()
        self.assertIn("Install the firewall", html)
        self.assertIn("Awaiting approval", html)
        self.assertNotIn(f'action="/tasks/{self.task.pk}/status/"', html)


class EmailChoiceTests(ApprovalTestCase):
    def test_the_choice_names_approvals_in_every_language(self):
        for language, label in (("en", "A task is given to me, or an approval concerns me"),
                                ("fr", "On me confie une tâche, ou une approbation me concerne"),
                                ("ar", "إسناد مهمة لي، أو موافقة تخصني")):
            with self.subTest(language=language):
                User.objects.filter(pk=self.sara.pk).update(language=language)
                self.login(self.sara)
                self.assertContains(self.client.get("/profile/"), escaped(label))


class LanguageTests(ApprovalTestCase):
    def test_french_and_arabic(self):
        self.approval()
        for language, ask, waiting in (("fr", escaped("Demander l'approbation"), escaped("En attente d'approbation")),
                                       ("ar", "طلب الموافقة", "بانتظار الموافقة")):
            with self.subTest(language=language):
                User.objects.filter(pk=self.sara.pk).update(language=language)
                self.assertIn(ask, self.page(self.sara))
                Task.objects.filter(pk=self.task.pk).update(status=AWAITING)
                self.assertIn(waiting, self.page(self.sara))
                Task.objects.filter(pk=self.task.pk).update(status="todo")

    def test_the_bell_in_three_languages(self):
        self.approval()
        self.ask()
        self.put("in_progress", by=self.omar)
        Notification.objects.create(recipient=self.sara, kind="sent_back", task=self.task, actor=self.omar)
        Notification.objects.create(recipient=self.sara, kind="approved", task=self.task, actor=self.omar)
        for person, language, text in ((self.omar, "en", "asks for your approval"),
                                       (self.sara, "en", "sent your task"),
                                       (self.sara, "en", "approved your task"),
                                       (self.omar, "fr", "demande votre approbation"),
                                       (self.sara, "ar", "أصبحت قيد التنفيذ من جديد")):
            with self.subTest(language=language, text=text):
                User.objects.filter(pk=person.pk).update(language=language)
                self.login(person)
                self.assertContains(self.client.get("/notifications/"), text)

    def test_the_emails_in_each_persons_language(self):
        self.approval()
        User.objects.filter(pk=self.omar.pk).update(language="fr")
        User.objects.filter(pk=self.lina.pk).update(language="ar")
        self.ask()
        subjects = {email.to[0]: email.subject for email in mail.outbox}
        self.assertEqual(subjects["omar@example.com"], "Approbation demandée : Install the firewall")
        self.assertEqual(subjects["lina@example.com"], "طلب موافقة: Install the firewall")


class ApproverReminderTests(ApprovalTestCase):
    """Item 2 of the clean-up: the daily reminder of the people who approve lists the tasks waiting for them."""

    def setUp(self):
        self.approval()
        self.put(AWAITING, by=self.sara)  # Install the firewall, due in 5 days
        self.no_date = Task.objects.create(project=self.project, title="No date", assignee=self.nadia)
        self.put(AWAITING, task=self.no_date, by=self.nadia)

    def waiting(self, person):
        from projects.emails import reminder_for

        reminder = reminder_for(User.objects.get(pk=person.pk), timezone.localdate())
        sections = {section.title: section for section in reminder["sections"]}
        section = sections.get("Waiting for your approval")
        return [task.title for task in section.tasks] if section else [], reminder

    def test_managers_co_managers_and_admins(self):
        for person in (self.omar, self.lina, self.amina):
            with self.subTest(person=person.username):
                titles, reminder = self.waiting(person)
                self.assertEqual(titles, ["Install the firewall", "No date"])
                self.assertIn("2 waiting for your approval", reminder["subject"])
        for person in (self.sara, self.nadia, self.eva, self.karim):
            with self.subTest(person=person.username):
                self.assertEqual(self.waiting(person)[0], [])

    def test_only_projects_they_approve_in_and_never_archived(self):
        from projects.archive import archive_project, archive_task

        elsewhere = Project.objects.create(name="Elsewhere", manager=self.karim, requires_approval=True)
        other = Task.objects.create(project=elsewhere, title="Elsewhere task", assignee=self.karim)
        change_status(other, AWAITING, by=self.karim)
        self.assertNotIn("Elsewhere task", self.waiting(self.omar)[0])
        self.assertIn("Elsewhere task", self.waiting(self.amina)[0])  # an admin approves everywhere
        archive_task(Task.objects.get(pk=self.no_date.pk), by=self.omar)
        self.assertEqual(self.waiting(self.omar)[0], ["Install the firewall"])
        archive_project(Project.objects.get(pk=self.project.pk), by=self.omar)
        self.assertEqual(self.waiting(self.omar)[0], [])

    def test_the_email_in_each_language(self):
        from projects.emails import render_email, reminder_for

        for language, title, footer in (
                ("en", "Waiting for your approval", "or when tasks wait for your approval"),
                ("fr", "En attente de votre approbation", "ou quand des tâches attendent votre approbation"),
                ("ar", "بانتظار موافقتك", "أو عندما تنتظر مهام موافقتك")):
            with self.subTest(language=language):
                User.objects.filter(pk=self.omar.pk).update(language=language)
                omar = User.objects.get(pk=self.omar.pk)
                text, html = render_email("reminder", reminder_for(omar, timezone.localdate()), language)
                self.assertIn(title, html)
                self.assertIn(footer, html)
                self.assertIn("No date", text)
