"""People on this task (release 1.6, no database change): the responsible person (the assignee), then the people of
the subtasks (for a subtask, of its main task and sibling subtasks), each once, active accounts only. On the task
page and, as small pictures, on the board's cards."""

from django.db import connection
from django.test.utils import CaptureQueriesContext

from accounts.models import User
from projects.models import ProjectMember, Task

from .base import TeamTestCase


class PeopleTestCase(TeamTestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        # Firewall (from TeamTestCase): "Install the firewall" is Sara's. Its subtasks: Lina (twice), Nadia, Dave
        # (deactivated), nobody, and Sara herself (the responsible person, not repeated)
        cls.lina = User.objects.create_user("lina", "lina@example.com", first_name="Lina")
        cls.nadia = User.objects.create_user("nadia", "nadia@example.com", first_name="Nadia")
        cls.dave = User.objects.create_user("dave", "dave@example.com", first_name="Dave")
        cls.eva = User.objects.create_user("eva", "eva@example.com", first_name="Eva", role=User.Role.EXECUTIVE)
        for person in (cls.lina, cls.nadia, cls.dave):
            ProjectMember.objects.create(project=cls.project, user=person)

        def sub(title, person):
            return Task.objects.create(project=cls.project, parent=cls.task, title=title, assignee=person)

        cls.sub_lina = sub("Cables", cls.lina)
        sub("Rack", cls.nadia)
        sub("Labels", cls.lina)
        sub("Old job", cls.dave)
        sub("Nobody's", None)
        sub("Check", cls.sara)
        User.objects.filter(pk=cls.dave.pk).update(is_active=False)

    def people(self, task):
        return Task.objects.get(pk=task.pk).people_on_task()


class PeopleListTests(PeopleTestCase):
    def test_a_main_task_with_subtasks(self):
        responsible, others = self.people(self.task)
        self.assertEqual(responsible, self.sara)
        self.assertEqual(others, [self.lina, self.nadia])  # Lina once, no Dave, Sara not repeated

    def test_a_task_without_subtasks(self):
        alone = Task.objects.create(project=self.project, title="Alone", assignee=self.omar)
        self.assertEqual(self.people(alone), (self.omar, []))

    def test_a_subtask_shows_the_main_tasks_people_too(self):
        responsible, others = self.people(self.sub_lina)
        self.assertEqual(responsible, self.lina)
        self.assertEqual(others, [self.nadia, self.sara])  # the main task's Sara, the sibling's Nadia; Lina once

    def test_nobody_responsible(self):
        Task.objects.filter(pk=self.task.pk).update(assignee=None)
        responsible, others = self.people(self.task)
        self.assertIsNone(responsible)
        self.assertEqual(others, [self.lina, self.nadia, self.sara])

    def test_a_deactivated_responsible_person_is_left_out_too(self):
        Task.objects.filter(pk=self.task.pk).update(assignee=self.dave)
        responsible, others = self.people(self.task)
        self.assertIsNone(responsible)
        self.assertNotIn(self.dave, others)


class TaskPageTests(PeopleTestCase):
    def page(self, person, task=None):
        self.login(person)
        return self.client.get(f"/tasks/{(task or self.task).pk}/")

    def test_the_box(self):
        html = self.page(self.lina).content.decode()
        start = html.index('id="people-on-task"')
        box = html[start:html.index('<div class="card mb-4"', start)]  # up to the next card
        self.assertIn("People on this task", box)
        self.assertIn('<span class="badge bg-blue-lt">Responsible</span>', box)
        self.assertLess(box.index("Sara Ben"), box.index("Lina"))  # the responsible person first
        self.assertIn(f'href="/people/{self.lina.pk}/"', box)  # the existing link rule
        self.assertEqual(box.count(f'href="/people/{self.lina.pk}/"'), 1)  # once
        self.assertNotIn("Dave", box)

    def test_no_box_when_there_is_nobody(self):
        lonely = Task.objects.create(project=self.project, title="Lonely")
        self.assertNotContains(self.page(self.omar, lonely), 'id="people-on-task"')

    def test_every_role(self):
        for person in (self.amina, self.omar, self.lina, self.sara, self.eva):
            with self.subTest(person=person.username):
                self.assertContains(self.page(person), 'id="people-on-task"')
        self.assertEqual(self.page(self.karim).status_code, 404)

    def test_french_and_arabic(self):
        for language, title, label in (("fr", "Personnes sur cette tâche", "Responsable"),
                                       ("ar", "الأشخاص في هذه المهمة", "المسؤول")):
            with self.subTest(language=language):
                User.objects.filter(pk=self.lina.pk).update(language=language)
                page = self.page(self.lina)
                self.assertContains(page, title)
                self.assertContains(page, f'<span class="badge bg-blue-lt">{label}</span>')


class BoardTests(PeopleTestCase):
    def card(self, html, task):
        start = html.index(f'data-id="{task.pk}"')
        return html[start:html.index('<div class="card card-sm', start + 1) if '<div class="card card-sm' in html[start + 1:]
                    else len(html)]

    def board(self, person=None):
        self.login(person or self.omar)
        return self.client.get(f"/projects/{self.project.pk}/board/").content.decode()

    def test_a_main_tasks_card_shows_its_subtasks_people(self):
        card = self.card(self.board(), self.task)
        self.assertIn('title="Sara Ben">SB</span>', card)  # its own person, as before
        self.assertIn('<span class="visually-hidden">Lina, Nadia</span>', card)  # then its subtasks' people
        self.assertNotIn("Dave", card)

    def test_at_most_three_then_plus(self):
        for name in ("Ali", "Badr", "Chams"):
            person = User.objects.create_user(name.lower(), first_name=name)
            ProjectMember.objects.create(project=self.project, user=person)
            Task.objects.create(project=self.project, parent=self.task, title=name, assignee=person)
        card = self.card(self.board(), self.task)
        self.assertEqual(card.count('class="avatar avatar-xs flex-shrink-0"'), 1 + 3)  # Sara, then 3
        self.assertIn('title="Lina, Nadia">+2</span>', card)  # Ali, Badr, Chams shown; Lina and Nadia behind "+2"

    def test_a_subtasks_card_keeps_only_its_person(self):
        card = self.card(self.board(), self.sub_lina)
        self.assertNotIn("avatar-list-stacked", card)

    def test_no_new_query_per_card(self):
        def queries():
            with CaptureQueriesContext(connection) as captured:
                self.board()
            return len(captured)

        self.login(self.omar)
        before = queries()
        for number in range(5):
            main = Task.objects.create(project=self.project, title=f"Main {number}", assignee=self.omar)
            Task.objects.create(project=self.project, parent=main, title=f"Sub {number}", assignee=self.lina)
        self.assertEqual(queries(), before)

    def test_no_new_query_per_card_for_a_team_member_either(self):
        # Who may move a card asks about the project's co-managers: once for the page, not once per card
        def queries():
            with CaptureQueriesContext(connection) as captured:
                self.board(self.lina)
            return len(captured)

        self.login(self.lina)  # (then each count logs in the same way)
        before = queries()
        for number in range(5):
            Task.objects.create(project=self.project, title=f"More {number}", assignee=self.nadia)
        self.assertEqual(queries(), before)

    def test_every_role_sees_the_same_board(self):
        for person in (self.amina, self.omar, self.lina, self.sara, self.eva):
            with self.subTest(person=person.username):
                self.assertIn('<span class="visually-hidden">Lina, Nadia</span>', self.card(self.board(person), self.task))
        self.login(self.karim)
        self.assertEqual(self.client.get(f"/projects/{self.project.pk}/board/").status_code, 404)
