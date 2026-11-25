"""Archiving instead of deleting (release 1.6, projects/archive.py).

A project is archived and restored by admins and its main manager; a task by any editor of its project. An archived
item is read-only and hidden from the lists of work, but the people who see it today still open it (a link, the
"Archived" filter, the project page's "Archived tasks"), with a banner. Status, links and records stay as they are."""

import io
import shutil
import tempfile
from datetime import timedelta

from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from openpyxl import load_workbook

from accounts.models import User
from projects.archive import (
    ArchiveRefused,
    archive_project,
    archive_task,
    can_archive_project,
    can_archive_task,
    restore_project,
    restore_task,
)
from projects.contributions import figures_for
from projects.emails import reminder_for
from projects.models import Comment, Notification, Project, ProjectMember, Task
from projects.status import change_status

from .base import TeamTestCase, days_from_today
from .test_blocking import form_data


class ArchiveTestCase(TeamTestCase):
    """Firewall (Omar manages it): Lina is a co-manager, Nadia a member, Eva an executive; Karim is outside.
    "Zeta cabling" is Sara's, late, with two subtasks; "Zeta labels" is done and heavy (weight 5)."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        User.objects.update(language="en")
        cls.lina = User.objects.create_user("lina", "lina@example.com", first_name="Lina", language="en")
        cls.nadia = User.objects.create_user("nadia", "nadia@example.com", first_name="Nadia", language="en")
        cls.eva = User.objects.create_user("eva", "eva@example.com", first_name="Eva", role=User.Role.EXECUTIVE)
        ProjectMember.objects.create(project=cls.project, user=cls.lina, is_manager=True)
        ProjectMember.objects.create(project=cls.project, user=cls.nadia)
        cls.zeta = Task.objects.create(project=cls.project, title="Zeta cabling", assignee=cls.sara,
                                       due_date=days_from_today(-2))
        cls.sub_one = Task.objects.create(project=cls.project, parent=cls.zeta, title="Zeta sub one", assignee=cls.nadia)
        cls.sub_two = Task.objects.create(project=cls.project, parent=cls.zeta, title="Zeta sub two")
        cls.labels = Task.objects.create(project=cls.project, title="Zeta labels", status="done", weight=5)

    def fresh(self, item):
        return type(item).objects.get(pk=item.pk)

    def post(self, person, address, data=None):
        self.login(person)
        return self.client.post(address, data or {})

    def html(self, person, address):
        self.login(person)
        response = self.client.get(address)
        self.assertEqual(response.status_code, 200, address)
        return response.content.decode()


class WhoTests(ArchiveTestCase):
    def test_a_project_admins_and_the_main_manager_only(self):
        for person, allowed in ((self.amina, True), (self.omar, True), (self.lina, False), (self.sara, False),
                                (self.nadia, False), (self.eva, False)):
            with self.subTest(person=person.username):
                self.assertEqual(can_archive_project(self.fresh(self.project), person), allowed)
        self.assertEqual(self.post(self.lina, f"/projects/{self.project.pk}/archive/").status_code, 403)
        self.assertEqual(self.post(self.eva, f"/projects/{self.project.pk}/archive/").status_code, 403)
        self.assertEqual(self.post(self.karim, f"/projects/{self.project.pk}/archive/").status_code, 404)
        self.assertFalse(self.fresh(self.project).is_archived)
        self.assertEqual(self.post(self.omar, f"/projects/{self.project.pk}/archive/").status_code, 302)
        project = self.fresh(self.project)
        self.assertEqual((project.is_archived, project.archived_by), (True, self.omar))

    def test_a_task_any_editor(self):
        for person, allowed in ((self.amina, True), (self.omar, True), (self.lina, True), (self.sara, False),
                                (self.nadia, False), (self.eva, False)):
            with self.subTest(person=person.username):
                self.assertEqual(can_archive_task(self.fresh(self.zeta), person), allowed)
        self.assertEqual(self.post(self.sara, f"/tasks/{self.zeta.pk}/archive/").status_code, 403)
        self.assertEqual(self.post(self.lina, f"/tasks/{self.zeta.pk}/archive/").status_code, 302)
        self.assertEqual(self.fresh(self.zeta).archived_by, self.lina)
        self.assertEqual(self.post(self.sara, f"/tasks/{self.zeta.pk}/restore/").status_code, 403)
        self.assertEqual(self.post(self.lina, f"/tasks/{self.zeta.pk}/restore/").status_code, 302)
        self.assertIsNone(self.fresh(self.zeta).archived_at)

    def test_a_restore_by_a_co_manager_is_refused_for_a_project(self):
        archive_project(self.fresh(self.project), by=self.omar)
        self.assertEqual(self.post(self.lina, f"/projects/{self.project.pk}/restore/").status_code, 403)
        self.assertEqual(self.post(self.amina, f"/projects/{self.project.pk}/restore/").status_code, 302)
        self.assertFalse(self.fresh(self.project).is_archived)

    def test_archived_by_becomes_empty_when_the_account_is_deleted(self):
        zed = User.objects.create_user("zed", role=User.Role.ADMIN)
        archive_task(self.fresh(self.labels), by=zed)
        zed.delete()
        task = self.fresh(self.labels)
        self.assertIsNotNone(task.archived_at)
        self.assertIsNone(task.archived_by)
        self.assertIn("A deleted user", self.html(self.omar, f"/tasks/{task.pk}/"))


class CascadeTests(ArchiveTestCase):
    def test_a_main_task_takes_its_subtasks_and_brings_them_back(self):
        archive_task(self.fresh(self.sub_two), by=self.omar)  # archived on its own, earlier
        earlier = self.fresh(self.sub_two).archived_at
        archive_task(self.fresh(self.zeta), by=self.omar)
        self.assertIsNotNone(self.fresh(self.sub_one).archived_at)
        self.assertEqual(self.fresh(self.sub_two).archived_at, earlier)  # kept as it was
        restore_task(self.fresh(self.zeta), by=self.omar)
        self.assertIsNone(self.fresh(self.sub_one).archived_at)
        self.assertIsNotNone(self.fresh(self.sub_two).archived_at)  # it stays archived

    def test_a_subtask_of_an_archived_main_task_cant_come_back_alone(self):
        archive_task(self.fresh(self.zeta), by=self.omar)
        response = self.post(self.omar, f"/tasks/{self.sub_one.pk}/restore/")
        self.assertContains(self.client.get(response.url), "restore the main task first")
        self.assertIsNotNone(self.fresh(self.sub_one).archived_at)

    def test_a_task_of_an_archived_project(self):
        archive_task(self.fresh(self.labels), by=self.omar)
        archive_project(self.fresh(self.project), by=self.omar)
        self.assertIsNone(self.fresh(self.zeta).archived_at)  # not archived itself...
        self.assertTrue(self.fresh(self.zeta).is_archived)  # ...but read-only with its project
        response = self.post(self.omar, f"/tasks/{self.labels.pk}/restore/")
        self.assertContains(self.client.get(response.url), "restore the project first")
        self.assertIn("The project of this task was archived", self.html(self.sara, f"/tasks/{self.zeta.pk}/"))
        with self.assertRaises(ArchiveRefused):
            archive_task(self.fresh(self.zeta), by=self.omar)
        restore_project(self.fresh(self.project), by=self.omar)
        self.assertFalse(self.fresh(self.zeta).is_archived)
        self.assertIsNotNone(self.fresh(self.labels).archived_at)  # archived on its own: stays archived

    def test_status_records_and_links_stay_as_they_were(self):
        change_status(self.fresh(self.zeta), "blocked", by=self.omar, reason="No cable")
        waiting = Task.objects.create(project=self.project, title="Zeta test", assignee=self.nadia)
        waiting.depends_on.add(self.zeta)
        archive_task(self.fresh(self.zeta), by=self.omar)
        task = self.fresh(self.zeta)
        self.assertEqual(task.status, "blocked")
        self.assertTrue(task.blocks.filter(ended_at__isnull=True).exists())  # the block stays open
        self.assertEqual(self.fresh(waiting).waiting_for, [])  # stops waiting for it, silently
        self.assertTrue(waiting.depends_on.filter(pk=task.pk).exists())  # the link is kept
        self.assertFalse(Notification.objects.filter(kind="unblocked").exists())
        restore_task(task, by=self.omar)
        self.assertEqual(self.fresh(self.zeta).status, "blocked")
        self.assertEqual([t.pk for t in self.fresh(waiting).waiting_for], [self.zeta.pk])  # waits again

    def test_a_task_awaiting_approval_keeps_waiting(self):
        Project.objects.filter(pk=self.project.pk).update(requires_approval=True)
        change_status(self.fresh(self.zeta), "awaiting_approval", by=self.sara)
        archive_task(self.fresh(self.zeta), by=self.omar)
        restore_task(self.fresh(self.zeta), by=self.omar)
        self.assertEqual(self.fresh(self.zeta).status, "awaiting_approval")


class HiddenTests(ArchiveTestCase):
    """Before archiving, "Zeta cabling" (late, Sara's) and the project show; after, they don't."""

    def shown(self, person, address, text):
        return text in self.html(person, address)

    def test_an_archived_task_leaves_every_list(self):
        p = self.project.pk
        places = [(self.sara, "/"), (self.sara, "/my-tasks/"), (self.amina, "/dashboard/"),
                  (self.omar, f"/projects/{p}/"), (self.omar, f"/projects/{p}/board/"),
                  (self.omar, f"/projects/{p}/timeline/"), (self.omar, f"/projects/{p}/report/"),
                  (self.amina, "/administration/tasks/"), (self.amina, "/administration/tasks/?state=late"),
                  (self.omar, f"/people/{self.sara.pk}/"), (self.amina, f"/administration/users/{self.sara.pk}/")]
        Task.objects.filter(pk=self.zeta.pk).update(start_date=days_from_today(-5))  # (on the timeline)
        for person, address in places:
            with self.subTest(before=address):
                self.assertTrue(self.shown(person, address, "Zeta cabling"))
        archive_task(self.fresh(self.zeta), by=self.omar)
        for person, address in places:
            html = self.html(person, address)
            if address == f"/projects/{p}/":  # only in its "Archived tasks" section, at the bottom
                html = html[:html.index('id="archived-tasks"')]
            with self.subTest(after=address):
                self.assertNotIn("Zeta cabling", html)
        self.assertIn("Zeta cabling", self.html(self.amina, "/administration/tasks/?state=archived"))

    def test_the_counts_figures_exports_and_reminder(self):
        def counts():
            self.login(self.amina)
            kpis = {kpi["label"]: kpi["value"] for kpi in self.client.get("/dashboard/").context["kpis"]}
            workbook = load_workbook(io.BytesIO(self.client.get(f"/projects/{self.project.pk}/export.xlsx").content))
            titles = {row[0] for row in workbook["Tasks"].iter_rows(min_row=2, values_only=True)}
            figures = figures_for([self.sara.pk])[self.sara.pk]
            project = Project.objects.with_task_counts().get(pk=self.project.pk)
            reminder = reminder_for(self.fresh(self.sara), timezone.localdate())
            reminded = {task.title for section in reminder["sections"] for task in section.tasks}
            return (kpis["Overdue tasks"], "Zeta cabling" in titles, figures.overdue, project.task_total,
                    self.client.get("/administration/").context["late_tasks"], "Zeta cabling" in reminded)

        self.assertEqual(counts(), (1, True, 1, 5, 1, True))
        archive_task(self.fresh(self.zeta), by=self.omar)
        self.assertEqual(counts(), (0, False, 0, 2, 0, False))  # Install the firewall and Zeta labels are left

    def test_progress_leaves_out_archived_tasks(self):
        project = Project.objects.with_task_counts().get(pk=self.project.pk)
        before = project.progress
        archive_task(self.fresh(self.labels), by=self.omar)  # the heavy done task
        project = Project.objects.with_task_counts().get(pk=self.project.pk)
        self.assertLess(project.progress, before)
        self.assertEqual(project.progress, self.fresh(self.project).progress)  # both ways agree

    def test_an_archived_project_leaves_the_lists_and_has_a_filter(self):
        places = [(self.sara, "/projects/"), (self.sara, "/projects/?status=all"),
                  (self.sara, "/projects/?status=in_progress"), (self.amina, "/administration/projects/"),
                  (self.sara, "/my-tasks/"), (self.amina, "/dashboard/")]
        self.login(self.sara)
        cards_before = {card["filter"]: card["count"] for card in self.client.get("/").context["project_cards"]}
        archive_project(self.fresh(self.project), by=self.omar)
        for person, address in places:
            with self.subTest(address=address):
                self.assertNotIn("Firewall", self.html(person, address))
        self.login(self.sara)
        cards = {card["filter"]: card["count"] for card in self.client.get("/").context["project_cards"]}
        self.assertEqual(cards["in_progress"], cards_before["in_progress"] - 1)
        # A person's page lists their projects without it (its figures still count its done work: see TimeTests)
        self.login(self.omar)
        self.assertNotIn(self.project.pk, [p.pk for p in self.client.get(f"/people/{self.sara.pk}/").context["member_projects"]])
        self.assertIn("Firewall", self.html(self.sara, "/projects/?status=archived"))
        self.assertIn("Firewall", self.html(self.amina, "/administration/projects/?status=archived"))
        self.assertIn("Firewall", self.html(self.eva, "/projects/?status=archived"))
        self.assertNotIn("Firewall", self.html(self.karim, "/projects/?status=archived"))


class ReadOnlyPageTests(ArchiveTestCase):
    def test_the_archived_projects_page(self):
        archive_project(self.fresh(self.project), by=self.omar)
        html = self.html(self.omar, f"/projects/{self.project.pk}/")
        self.assertIn('id="archived-banner"', html)
        self.assertIn(f'action="/projects/{self.project.pk}/restore/"', html)
        for gone in (f"/projects/{self.project.pk}/edit/", f"/projects/{self.project.pk}/archive/", "tasks/new/",
                     "/team/add/"):
            self.assertNotIn(gone, html)
        html = self.html(self.lina, f"/projects/{self.project.pk}/")  # a co-manager: no Restore
        self.assertIn('id="archived-banner"', html)
        self.assertNotIn("/restore/", html)
        self.assertIn('id="archived-banner"', self.html(self.sara, f"/projects/{self.project.pk}/board/"))
        self.assertIn('id="archived-banner"', self.html(self.eva, f"/projects/{self.project.pk}/timeline/"))
        self.assertEqual(self.client.get(f"/projects/{self.project.pk}/edit/").status_code, 403)

    def test_the_archived_tasks_page_and_section(self):
        archive_task(self.fresh(self.zeta), by=self.omar)
        html = self.html(self.sara, f"/tasks/{self.zeta.pk}/")
        self.assertIn('id="archived-banner"', html)
        for gone in ("/status/", "/edit/", "/comments/add/", "/files/add/", "/restore/", "/archive/"):
            self.assertNotIn(gone, html)
        self.assertIn(f'action="/tasks/{self.zeta.pk}/restore/"', self.html(self.lina, f"/tasks/{self.zeta.pk}/"))
        section = self.html(self.omar, f"/projects/{self.project.pk}/")
        section = section[section.index('id="archived-tasks"'):]
        self.assertIn("Zeta cabling", section)
        self.assertIn(f'action="/tasks/{self.zeta.pk}/restore/"', section)
        self.assertNotIn("/restore/", self.html(self.sara, f"/projects/{self.project.pk}/"))

    def test_an_old_notification_still_opens_the_task(self):
        note = Notification.objects.create(recipient=self.sara, kind="assigned", task=self.zeta, actor=self.omar)
        archive_task(self.fresh(self.zeta), by=self.omar)
        self.login(self.sara)
        self.assertRedirects(self.client.get(f"/notifications/{note.pk}/"), f"/tasks/{self.zeta.pk}/")
        self.assertContains(self.client.get("/notifications/"), "Zeta cabling")

    def test_the_activity_says_archived_and_restored(self):
        archive_task(self.fresh(self.zeta), by=self.omar)
        restore_task(self.fresh(self.zeta), by=self.omar)
        archive_project(self.fresh(self.project), by=self.omar)
        html = self.html(self.omar, "/activity/")
        for text in ("archived the task", "restored the task", "archived the project"):
            self.assertIn(text, html)

    def test_french_and_arabic(self):
        archive_task(self.fresh(self.zeta), by=self.omar)
        for language, archived, restore in (("fr", "Archivage le", "Restaurer"), ("ar", "الأرشفة في", "استعادة")):
            with self.subTest(language=language):
                User.objects.filter(pk=self.omar.pk).update(language=language)
                html = self.html(self.omar, f"/tasks/{self.zeta.pk}/")
                self.assertIn(archived, html)
                self.assertIn(restore, html)


class AdminPanelTests(ArchiveTestCase):
    def test_an_archived_task_is_read_only_there(self):
        archive_task(self.fresh(self.zeta), by=self.omar)
        self.login(self.amina)
        url = f"/admin/projects/task/{self.zeta.pk}/change/"
        page = self.client.get(url)
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, 'name="_save"')
        self.assertEqual(self.client.post(url, {"title": "Changed"}).status_code, 403)
        version = self.fresh(self.zeta).history.earliest()
        revert = f"/admin/projects/task/{self.zeta.pk}/history/{version.history_id}/"
        self.assertEqual(self.client.post(revert, {"title": "Changed"}).status_code, 403)
        self.assertEqual(self.fresh(self.zeta).title, "Zeta cabling")

    def test_an_archived_project_and_its_tasks_table(self):
        archive_task(self.fresh(self.labels), by=self.omar)
        self.login(self.amina)
        url = f"/admin/projects/project/{self.project.pk}/change/"
        self.assertNotContains(self.client.get(url), "Zeta labels")  # not in the tasks table
        archive_project(self.fresh(self.project), by=self.omar)
        self.assertEqual(self.client.post(url, {"name": "Changed"}).status_code, 403)
        add = "/admin/projects/task/add/"
        response = self.client.post(add, form_data(self.client.get(add), title=["New"], project=[str(self.project.pk)],
                                                   status=["todo"], priority=["medium"], weight=["1"], position=["0"]))
        self.assertContains(response, "This project is archived")
        self.assertFalse(Task.objects.filter(title="New").exists())

    def test_a_revert_never_archives_or_restores(self):
        archive_task(self.fresh(self.labels), by=self.omar)
        archived_version = self.fresh(self.labels).history.latest()
        restore_task(self.fresh(self.labels), by=self.omar)
        self.login(self.amina)
        url = f"/admin/projects/task/{self.labels.pk}/history/{archived_version.history_id}/"
        self.client.post(url, form_data(self.client.get(url)))
        self.assertIsNone(self.fresh(self.labels).archived_at)


class OlderVersionAndQueryTests(ArchiveTestCase):
    def test_a_row_written_by_an_older_version_isnt_archived(self):
        with connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO projects_task (project_id, title, description, status, priority, is_milestone, position,"
                " weight, created_at, updated_at) VALUES (%s, 'Written by 1.5.0', '', 'todo', 'medium', false, 0, 1,"
                " now(), now()) RETURNING id", [self.project.pk])
            pk = cursor.fetchone()[0]
        self.assertIsNone(Task.objects.get(pk=pk).archived_at)

    def test_the_archived_lists_need_no_query_per_task(self):
        def count(address):
            with CaptureQueriesContext(connection) as captured:
                self.client.get(address)
            return len(captured)

        archive_task(self.fresh(self.labels), by=self.omar)
        self.login(self.omar)
        before = count(f"/projects/{self.project.pk}/")
        for number in range(4):
            archive_task(Task.objects.create(project=self.project, title=f"Old {number}", assignee=self.sara),
                         by=self.omar)
        self.assertEqual(count(f"/projects/{self.project.pk}/"), before)
        self.login(self.amina)
        before = count("/administration/tasks/?state=archived")
        archive_task(Task.objects.create(project=self.project, title="Old more", assignee=self.sara), by=self.omar)
        self.assertEqual(count("/administration/tasks/?state=archived"), before)


@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class ContentTests(ArchiveTestCase):
    """Comments and files of an archived task: read, not added or deleted."""

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        from django.conf import settings
        shutil.rmtree(settings.MEDIA_ROOT, ignore_errors=True)

    def test_comments_and_files(self):
        comment = Comment.objects.create(task=self.zeta, author=self.sara, body="Cable ordered")
        archive_task(self.fresh(self.zeta), by=self.omar)
        self.assertIn("Cable ordered", self.html(self.sara, f"/tasks/{self.zeta.pk}/"))
        self.assertEqual(self.post(self.sara, f"/tasks/{self.zeta.pk}/comments/add/", {"body": "More"}).status_code, 403)
        self.assertEqual(self.post(self.sara, f"/comments/{comment.pk}/delete/").status_code, 403)
        upload = SimpleUploadedFile("plan.pdf", b"%PDF-1.4 test")
        self.assertEqual(self.post(self.omar, f"/tasks/{self.zeta.pk}/files/add/", {"file": upload}).status_code, 403)
        self.assertEqual(Comment.objects.filter(task=self.zeta).count(), 1)
        self.assertFalse(self.zeta.attachments.exists())


class TimeTests(ArchiveTestCase):
    def test_done_work_in_archived_items_still_counts_for_the_person(self):
        Task.objects.filter(pk=self.labels.pk).update(assignee=self.sara, completed_at=timezone.now() - timedelta(days=1))
        before = figures_for([self.sara.pk])[self.sara.pk].done_long
        archive_task(self.fresh(self.labels), by=self.omar)
        archive_project(self.fresh(self.project), by=self.omar)
        self.assertEqual(figures_for([self.sara.pk])[self.sara.pk].done_long, before)
