"""Deleting (release 1.6, the owner's rule, projects/archive.py): only admins, and only an archived project or task (a
task of an archived project counts), after a confirmation; everyone else archives. The same in the admin panel: its
delete page, its bulk delete ("Delete selected") and the tasks table of a project's page. A guard refuses deleting
anything that isn't archived, whatever the path."""

from django.db import transaction

from accounts.models import User
from projects.archive import ArchivedItemWrite, archive_project, archive_task
from projects.models import Comment, Project, ProjectMember, Task

from .base import TeamTestCase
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

    def exists(self, item):
        return type(item).objects.filter(pk=item.pk).exists()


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

    def test_managers_and_co_managers_lose_delete(self):
        for person in (self.omar, self.lina, self.sara):
            with self.subTest(person=person.username):
                self.login(person)
                self.assertEqual(self.client.get(f"/tasks/{self.old.pk}/delete/").status_code, 403)
                self.assertEqual(self.client.post(f"/tasks/{self.old.pk}/delete/").status_code, 403)
                self.assertNotContains(self.client.get(f"/tasks/{self.old.pk}/"), "/delete/")
                self.assertNotContains(self.client.get(f"/tasks/{self.task.pk}/"), "/delete/")
        self.assertTrue(self.exists(self.old))

    def test_an_active_task_isnt_deleted_even_by_an_admin(self):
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
    def test_only_an_archived_project_by_an_admin(self):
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
        self.client.post(f"/projects/{self.project.pk}/delete/", {"name": "Firewall"})
        self.assertFalse(self.exists(self.project))
        self.assertFalse(Task.objects.exists())  # its tasks, archived or not, go with it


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

    def test_the_tasks_table_of_a_project_deletes_nothing(self):
        url = f"/admin/projects/project/{self.project.pk}/change/"
        page = self.client.get(url)
        self.assertNotContains(page, 'name="tasks-0-DELETE"')
        self.client.post(url, form_data(page, **{"tasks-0-DELETE": ["on"]}))
        self.assertTrue(self.exists(self.task))


class GuardTests(DeleteTestCase):
    def test_nothing_that_isnt_archived_is_deleted_whatever_the_path(self):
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

    def test_french_and_arabic(self):
        for language, text in (("fr", "Cette tâche archivée est supprimée définitivement"),
                               ("ar", "تُحذف هذه المهمة المؤرشفة نهائيًا")):
            with self.subTest(language=language):
                User.objects.filter(pk=self.amina.pk).update(language=language)
                self.login(self.amina)
                self.assertContains(self.client.get(f"/tasks/{self.old.pk}/delete/"), text)
