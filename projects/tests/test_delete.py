"""Deleting (release 1.6, the owner's rule, projects/archive.py): only admins, and only an archived project or task (a
task of an archived project counts), after a confirmation; everyone else archives. The owner's second points
(2026-12-08): an item nothing was added to yet (empty) is deleted without being archived, by the people who may archive
it. The same in the admin panel: its delete page, its bulk delete ("Delete selected") and the tasks table of a
project's page. A guard refuses deleting anything that is neither archived nor empty, whatever the path."""

from django.db import transaction
from django.utils import timezone

from accounts.models import User
from projects.archive import (ArchivedItemWrite, ArchiveRefused, archive_project, archive_task, delete_task,
                              is_empty)
from projects.models import Attachment, Comment, Notification, Project, ProjectMember, Task, TaskBlock, Ticket
from projects.status import change_status

from .base import TeamTestCase, days_from_today
from .test_blocking import form_data


class DeleteTestCase(TeamTestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        User.objects.update(language="en")
        cls.lina = User.objects.create_user("lina", "lina@example.com", first_name="Lina", language="en")
        ProjectMember.objects.create(project=cls.project, user=cls.lina, is_manager=True)
        cls.old = Task.objects.create(project=cls.project, title="Old cabling", assignee=cls.sara)
        cls.old_sub = Task.objects.create(project=cls.project, parent=cls.old, title="Old sub")
        Comment.objects.create(task=cls.old, author=cls.sara, body="Was done")
        archive_task(cls.old, by=cls.omar)
        # The task of TeamTestCase was started: something was added to it, it isn't empty
        Task.objects.filter(pk=cls.task.pk).update(status=Task.Status.IN_PROGRESS)
        cls.eva = User.objects.create_user("eva", first_name="Eva", role=User.Role.EXECUTIVE, language="en")

    def exists(self, item):
        return type(item).objects.filter(pk=item.pk).exists()

    def new_task(self, **fields):
        return Task.objects.create(project=self.project, title=fields.pop("title", "Typo"), assignee=self.sara, **fields)


class TaskDeleteTests(DeleteTestCase):
    def test_an_admin_deletes_an_archived_task_after_a_confirmation(self):
        self.login(self.amina)
        page = self.client.get(f"/tasks/{self.old.pk}/")
        self.assertContains(page, f'href="/tasks/{self.old.pk}/delete/"')  # in the archived banner
        confirm = self.client.get(f"/tasks/{self.old.pk}/delete/")
        self.assertContains(confirm, "This archived task is deleted for good")
        self.assertTrue(self.exists(self.old))  # nothing yet
        self.assertRedirects(self.client.post(f"/tasks/{self.old.pk}/delete/"), f"/projects/{self.project.pk}/")
        self.assertFalse(self.exists(self.old))
        self.assertFalse(self.exists(self.old_sub))  # its subtasks go with it
        self.assertFalse(Comment.objects.exists())

    def test_managers_and_co_managers_dont_delete_an_archived_task(self):
        for person in (self.omar, self.lina, self.sara):
            with self.subTest(person=person.username):
                self.login(person)
                self.assertEqual(self.client.get(f"/tasks/{self.old.pk}/delete/").status_code, 403)
                self.assertEqual(self.client.post(f"/tasks/{self.old.pk}/delete/").status_code, 403)
                self.assertNotContains(self.client.get(f"/tasks/{self.old.pk}/"), "/delete/")
                self.assertNotContains(self.client.get(f"/tasks/{self.task.pk}/"), "/delete/")
        self.assertTrue(self.exists(self.old))

    def test_a_task_with_work_isnt_deleted_without_archiving_even_by_an_admin(self):
        self.login(self.amina)
        response = self.client.post(f"/tasks/{self.task.pk}/delete/")
        self.assertEqual(response.status_code, 403)
        self.assertTrue(self.exists(self.task))
        self.assertNotContains(self.client.get(f"/tasks/{self.task.pk}/"), "/delete/")

    def test_a_task_of_an_archived_project_counts_as_archived(self):
        archive_project(Project.objects.get(pk=self.project.pk), by=self.omar)
        self.login(self.amina)
        self.assertContains(self.client.get(f"/tasks/{self.task.pk}/"), f"/tasks/{self.task.pk}/delete/")
        self.client.post(f"/tasks/{self.task.pk}/delete/")
        self.assertFalse(self.exists(self.task))


class ProjectDeleteTests(DeleteTestCase):
    def test_a_project_with_tasks_only_once_archived_by_an_admin(self):
        self.login(self.amina)
        self.assertEqual(self.client.get(f"/projects/{self.project.pk}/delete/").status_code, 403)
        self.assertNotContains(self.client.get(f"/projects/{self.project.pk}/"), "/delete/")
        self.assertNotContains(self.client.get(f"/projects/{self.project.pk}/edit/"), "/delete/")
        archive_project(Project.objects.get(pk=self.project.pk), by=self.omar)
        for person in (self.omar, self.lina, self.sara):
            self.login(person)
            self.assertEqual(self.client.post(f"/projects/{self.project.pk}/delete/",
                                              {"name": "Firewall"}).status_code, 403)
        self.login(self.amina)
        self.assertContains(self.client.get(f"/projects/{self.project.pk}/"), f"/projects/{self.project.pk}/delete/")
        confirm = self.client.get(f"/projects/{self.project.pk}/delete/")
        self.assertContains(confirm, "and everything in it")
        self.assertContains(confirm, f'href="/projects/{self.project.pk}/" class="btn">Cancel')  # not the edit form
        self.client.post(f"/projects/{self.project.pk}/delete/", {"name": "Firewall"})
        self.assertFalse(self.exists(self.project))
        self.assertFalse(Task.objects.exists())  # its tasks, archived or not, go with it


class EmptyTaskTests(DeleteTestCase):
    def test_what_counts_as_added(self):
        other = self.new_task(title="Other")

        def a_status_change_undone(task):
            change_status(task, Task.Status.IN_PROGRESS, by=self.sara)
            change_status(task, Task.Status.TODO, by=self.sara)

        cases = {
            "a comment": lambda task: Comment.objects.create(task=task, author=self.sara, body="Hi"),
            "a file": lambda task: Attachment.objects.create(task=task, file="attachments/a.txt", uploaded_by=self.sara),
            "a subtask": lambda task: Task.objects.create(project=self.project, parent=task, title="Sub"),
            "a task it waits for": lambda task: task.depends_on.add(other),
            "a task waiting for it": lambda task: other.depends_on.add(task),
            "a block, even ended": lambda task: TaskBlock.objects.create(task=task, reason="Wait", ended_at=timezone.now()),
            "the ticket it was made from": lambda task: Ticket.objects.create(title="Printer", opened_by=self.sara,
                                                                              task=task),
            "a status change, even undone": a_status_change_undone,
        }
        for name, add in cases.items():
            with self.subTest(added=name):
                task = self.new_task()
                self.assertTrue(is_empty(task))
                add(task)
                self.assertFalse(is_empty(task))
        self.assertFalse(is_empty(self.new_task(status=Task.Status.IN_PROGRESS)))  # made as In progress
        task = self.new_task()
        task.title, task.description, task.priority, task.weight = "Fixed", "Details", "high", 3
        task.assignee, task.due_date, task.is_milestone = self.omar, days_from_today(3), True
        task.save()
        self.assertTrue(is_empty(task))  # editing adds nothing

    def test_the_manager_a_co_manager_or_an_admin_deletes_it_from_its_page(self):
        for person in (self.omar, self.lina, self.amina):
            with self.subTest(person=person.username):
                task = self.new_task()
                Notification.objects.create(recipient=self.sara, kind=Notification.Kind.ASSIGNED, task=task)
                self.login(person)
                self.assertContains(self.client.get(f"/tasks/{task.pk}/"), f'href="/tasks/{task.pk}/delete/"')
                confirm = self.client.get(f"/tasks/{task.pk}/delete/")
                self.assertContains(confirm, "Nothing was added to this task yet")
                self.assertTrue(self.exists(task))  # nothing yet
                self.assertRedirects(self.client.post(f"/tasks/{task.pk}/delete/"), f"/projects/{self.project.pk}/")
                self.assertFalse(self.exists(task))
                self.assertFalse(Notification.objects.filter(task_id=task.pk).exists())  # its bell entry goes too

    def test_its_person_and_executives_dont(self):
        task = self.new_task()
        for person in (self.sara, self.eva):
            with self.subTest(person=person.username):
                self.login(person)
                self.assertNotContains(self.client.get(f"/tasks/{task.pk}/"), "/delete/")
                self.assertEqual(self.client.post(f"/tasks/{task.pk}/delete/").status_code, 403)
        self.assertTrue(self.exists(task))

    def test_once_something_is_added_it_can_only_be_archived(self):
        task = self.new_task()
        Comment.objects.create(task=task, author=self.sara, body="Started")
        self.login(self.omar)
        page = self.client.get(f"/tasks/{task.pk}/")
        self.assertNotContains(page, f'href="/tasks/{task.pk}/delete/"')
        self.assertContains(page, f'action="/tasks/{task.pk}/archive/"')
        response = self.client.post(f"/tasks/{task.pk}/delete/")
        self.assertContains(response, "so it can only be archived", status_code=403)
        self.assertTrue(self.exists(task))

    def test_archived_it_is_deleted_by_admins_only(self):
        task = self.new_task()
        archive_task(task, by=self.omar)
        self.login(self.omar)
        self.assertEqual(self.client.post(f"/tasks/{task.pk}/delete/").status_code, 403)
        self.login(self.amina)
        self.client.post(f"/tasks/{task.pk}/delete/")
        self.assertFalse(self.exists(task))

    def test_checked_again_when_deleting(self):
        task = self.new_task()
        opened_before = Task.objects.get(pk=task.pk)
        Comment.objects.create(task=task, author=self.sara, body="Meanwhile")
        with self.assertRaises(ArchiveRefused):
            delete_task(opened_before, by=self.omar)
        self.assertTrue(self.exists(task))


class EmptyProjectTests(DeleteTestCase):
    def test_what_counts_as_added(self):
        project = Project.objects.create(name="Typo", manager=self.omar)
        self.assertTrue(is_empty(project))
        project.description, project.status, project.budget, project.kind = "Details", "in_progress", 1000, "internal"
        project.save()
        self.assertTrue(is_empty(project))  # editing adds nothing
        ProjectMember.objects.create(project=project, user=self.omar)
        self.assertTrue(is_empty(project))  # its manager isn't "someone besides the manager"
        cases = {
            "a task": lambda project: Task.objects.create(project=project, title="First"),
            "an archived task": lambda project: archive_task(Task.objects.create(project=project, title="Old"),
                                                             by=self.omar),
            "a team member": lambda project: ProjectMember.objects.create(project=project, user=self.sara),
            "a co-manager": lambda project: ProjectMember.objects.create(project=project, user=self.lina,
                                                                         is_manager=True),
        }
        for name, add in cases.items():
            with self.subTest(added=name):
                project = Project.objects.create(name=name, manager=self.omar)
                add(project)
                self.assertFalse(is_empty(project))

    def test_its_manager_or_an_admin_deletes_it_from_its_page(self):
        for person in (self.omar, self.amina):
            with self.subTest(person=person.username):
                project = Project.objects.create(name="Typo", manager=self.omar)
                Notification.objects.create(recipient=self.omar, kind=Notification.Kind.MANAGER, project=project)
                self.login(person)
                self.assertContains(self.client.get(f"/projects/{project.pk}/"), f'href="/projects/{project.pk}/delete/"')
                confirm = self.client.get(f"/projects/{project.pk}/delete/")
                self.assertContains(confirm, "Nothing was added to the project <strong>Typo</strong> yet")
                self.assertContains(confirm, f'href="/projects/{project.pk}/" class="btn">Cancel')
                self.assertEqual(self.client.post(f"/projects/{project.pk}/delete/", {"name": "Wrong"}).status_code, 200)
                self.assertTrue(self.exists(project))  # its name must be typed
                self.assertRedirects(self.client.post(f"/projects/{project.pk}/delete/", {"name": "Typo"}), "/projects/")
                self.assertFalse(self.exists(project))
                self.assertFalse(Notification.objects.filter(project_id=project.pk).exists())

    def test_executives_dont_and_a_team_makes_it_archive_only(self):
        project = Project.objects.create(name="Typo", manager=self.omar)
        self.login(self.eva)
        self.assertNotContains(self.client.get(f"/projects/{project.pk}/"), "/delete/")
        self.assertEqual(self.client.post(f"/projects/{project.pk}/delete/", {"name": "Typo"}).status_code, 403)
        ProjectMember.objects.create(project=project, user=self.sara)
        self.login(self.omar)
        self.assertNotContains(self.client.get(f"/projects/{project.pk}/"), f'href="/projects/{project.pk}/delete/"')
        response = self.client.post(f"/projects/{project.pk}/delete/", {"name": "Typo"})
        self.assertContains(response, "so it can only be archived", status_code=403)
        self.assertTrue(self.exists(project))


class AdminPanelTests(DeleteTestCase):
    def setUp(self):
        self.login(self.amina)

    def test_the_delete_page(self):
        self.assertEqual(self.client.get(f"/admin/projects/task/{self.task.pk}/delete/").status_code, 403)
        self.assertEqual(self.client.post(f"/admin/projects/task/{self.task.pk}/delete/", {"post": "yes"}).status_code,
                         403)
        self.assertEqual(self.client.get(f"/admin/projects/project/{self.project.pk}/delete/").status_code, 403)
        self.assertTrue(self.exists(self.task))
        self.client.post(f"/admin/projects/task/{self.old.pk}/delete/", {"post": "yes"})
        self.assertFalse(self.exists(self.old))
        self.assertFalse(self.exists(self.old_sub))

    def test_the_bulk_delete_refuses_a_selection_with_an_active_item(self):
        data = {"action": "delete_selected", "_selected_action": [self.task.pk, self.old.pk], "post": "yes"}
        response = self.client.post("/admin/projects/task/", data)
        self.assertEqual(response.status_code, 403)
        self.assertTrue(self.exists(self.task))
        self.assertTrue(self.exists(self.old))
        self.client.post("/admin/projects/task/", {**data, "_selected_action": [self.old.pk]})
        self.assertFalse(self.exists(self.old))

    def test_the_bulk_delete_of_projects(self):
        other = Project.objects.create(name="Other", manager=self.omar)
        data = {"action": "delete_selected", "_selected_action": [self.project.pk, other.pk], "post": "yes"}
        self.assertEqual(self.client.post("/admin/projects/project/", data).status_code, 403)
        archive_project(Project.objects.get(pk=other.pk), by=self.amina)
        self.client.post("/admin/projects/project/", {**data, "_selected_action": [other.pk]})
        self.assertFalse(self.exists(other))
        self.assertTrue(self.exists(self.project))

    def test_empty_items_are_deleted_there_too(self):
        task = self.new_task()
        self.assertEqual(self.client.get(f"/admin/projects/task/{task.pk}/delete/").status_code, 200)
        self.client.post(f"/admin/projects/task/{task.pk}/delete/", {"post": "yes"})
        self.assertFalse(self.exists(task))
        project = Project.objects.create(name="Typo", manager=self.omar)
        self.client.post("/admin/projects/project/", {"action": "delete_selected", "_selected_action": [project.pk],
                                                      "post": "yes"})
        self.assertFalse(self.exists(project))

    def test_the_tasks_table_of_a_project_deletes_nothing(self):
        url = f"/admin/projects/project/{self.project.pk}/change/"
        page = self.client.get(url)
        self.assertNotContains(page, 'name="tasks-0-DELETE"')
        self.client.post(url, form_data(page, **{"tasks-0-DELETE": ["on"]}))
        self.assertTrue(self.exists(self.task))


class GuardTests(DeleteTestCase):
    def test_nothing_that_is_neither_archived_nor_empty_is_deleted_whatever_the_path(self):
        attempts = {
            "a task": lambda: Task.objects.get(pk=self.task.pk).delete(),
            "tasks at once": lambda: Task.objects.filter(pk=self.task.pk).delete(),
            "a project": lambda: Project.objects.get(pk=self.project.pk).delete(),
            "projects at once": lambda: Project.objects.all().delete(),
        }
        for name, attempt in attempts.items():
            with self.subTest(attempt=name), self.assertRaises(ArchivedItemWrite):
                with transaction.atomic():
                    attempt()
        self.assertTrue(self.exists(self.task))
        self.assertTrue(self.exists(self.project))

    def test_an_empty_item_goes_and_nothing_else_with_it(self):
        empty = self.new_task()
        with self.assertRaises(ArchivedItemWrite), transaction.atomic():
            Task.objects.filter(pk__in=[empty.pk, self.task.pk]).delete()
        self.assertTrue(self.exists(empty))  # all or nothing
        Task.objects.get(pk=empty.pk).delete()
        self.assertFalse(self.exists(empty))
        project = Project.objects.create(name="Typo", manager=self.omar)
        Project.objects.filter(pk=project.pk).delete()
        self.assertFalse(self.exists(project))

    def test_french_and_arabic(self):
        empty = self.new_task()
        for language, archived, empty_text in (
                ("fr", "Cette tâche archivée est supprimée définitivement", "encore été ajouté à cette tâche"),
                ("ar", "تُحذف هذه المهمة المؤرشفة نهائيًا", "لم يُضف شيء إلى هذه المهمة بعد")):
            with self.subTest(language=language):
                User.objects.filter(pk=self.amina.pk).update(language=language)
                self.login(self.amina)
                self.assertContains(self.client.get(f"/tasks/{self.old.pk}/delete/"), archived)
                self.assertContains(self.client.get(f"/tasks/{empty.pk}/delete/"), empty_text)
