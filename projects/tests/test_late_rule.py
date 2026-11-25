"""The one rule for "late" (projects/models.py late_tasks, release 1.6): an open task due before today is late, but a
task awaiting approval is late only if approval was asked after its due date (read from its history, like the "done
on time" figure). Every page, count, export and email that says "late" uses it, and the lists read it in their own
query (no query per task)."""

import io
from datetime import timedelta

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from openpyxl import load_workbook

from accounts.models import User
from projects.contributions import figures_for
from projects.emails import reminder_for
from projects.models import Project, Task
from projects.archive import archive_task
from projects.status import change_status

from .base import TeamTestCase, days_from_today

AWAITING = "awaiting_approval"


def ago(days):
    return timezone.now() - timedelta(days=days)


class LateRuleTestCase(TeamTestCase):
    """Firewall asks for approval. Due 3 days ago, all Sara's: "In time" (approval asked 5 days ago), "Asked late"
    (asked yesterday) and "Plain late" (in progress). Omar manages the project."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        User.objects.update(language="en")
        Project.objects.filter(pk=cls.project.pk).update(requires_approval=True)
        cls.project.refresh_from_db()
        cls.in_time = cls.waiting("In time", asked=ago(5))
        cls.asked_late = cls.waiting("Asked late", asked=ago(1))
        cls.plain_late = Task.objects.create(project=cls.project, title="Plain late", assignee=cls.sara,
                                             status="in_progress", due_date=days_from_today(-3))

    @classmethod
    def waiting(cls, title, asked, due=-3):
        task = Task.objects.create(project=cls.project, title=title, assignee=cls.sara, due_date=days_from_today(due))
        task.history.update(history_date=ago(30))  # created a month ago
        change_status(task, AWAITING, by=cls.sara)
        task.history.filter(pk=task.history.latest().pk).update(history_date=asked)
        return task

    def late_titles(self, queryset=None):
        return set((queryset or Task.objects).late().values_list("title", flat=True))


class RuleTests(LateRuleTestCase):
    def test_who_is_late(self):
        self.assertEqual(self.late_titles(), {"Asked late", "Plain late"})

    def test_asked_on_the_due_date_is_in_time(self):
        on_the_day = timezone.localtime().replace(hour=12, minute=0) - timedelta(days=3)
        self.waiting("On the day", asked=on_the_day)
        self.assertNotIn("On the day", self.late_titles())

    def test_not_due_yet_and_done_are_never_late(self):
        self.waiting("Later", asked=ago(1), due=4)
        Task.objects.create(project=self.project, title="Finished", status="done", due_date=days_from_today(-3))
        self.assertEqual(self.late_titles(), {"Asked late", "Plain late"})

    def test_a_save_while_it_waits_doesnt_restart_the_wait(self):
        task = Task.objects.get(pk=self.in_time.pk)
        task.description = "More details"
        task.save()  # today, after the due date
        self.assertNotIn("In time", self.late_titles())

    def test_sent_back_and_asked_again_after_the_due_date_is_late(self):
        task = Task.objects.get(pk=self.in_time.pk)
        change_status(task, "in_progress", by=self.omar, sent_back_reason="Missing labels")
        task.history.filter(pk=task.history.latest().pk).update(history_date=ago(4))
        self.assertIn("In time", self.late_titles())  # in progress again, past its due date
        change_status(task, AWAITING, by=self.sara)  # asked again today
        self.assertIn("In time", self.late_titles())

    def test_the_page_rule_and_the_query_rule_agree(self):
        for task in Task.objects.all():
            with self.subTest(task=task.title):
                fresh = Task.objects.get(pk=task.pk)  # without with_lateness: the property's own way
                listed = Task.objects.with_lateness().get(pk=task.pk)
                late = Task.objects.late().filter(pk=task.pk).exists()
                self.assertEqual((fresh.is_overdue, listed.is_overdue), (late, late))

    def test_with_the_option_off_late_is_as_before(self):
        Project.objects.filter(pk=self.project.pk).update(requires_approval=False)
        for task in Task.objects.filter(status=AWAITING):  # (archived: out of every list)
            archive_task(task, by=self.omar)
        due = Task.objects.not_archived().filter(due_date__lt=timezone.localdate()).exclude(status="done")
        self.assertEqual(self.late_titles(), set(due.values_list("title", flat=True)))


class EveryPlaceTests(LateRuleTestCase):
    """Two late tasks (Asked late, Plain late) and Install the firewall (not late) everywhere."""

    def test_the_project_counts_page_and_export(self):
        self.assertEqual(Project.objects.with_task_counts().get(pk=self.project.pk).task_overdue, 2)
        self.login(self.omar)
        self.assertEqual(self.client.get(f"/projects/{self.project.pk}/").context["project"].task_overdue, 2)
        response = self.client.get(f"/projects/{self.project.pk}/export.xlsx")
        sheet = load_workbook(io.BytesIO(response.content))["Tasks"]
        header = [cell.value for cell in sheet[1]]
        late = {row[0]: row[header.index("Late")] for row in sheet.iter_rows(min_row=2, values_only=True)}
        self.assertEqual({title for title, value in late.items() if value}, {"Asked late", "Plain late"})

    def test_the_dashboard(self):
        self.login(self.amina)
        context = self.client.get("/dashboard/").context
        kpis = {kpi["label"]: kpi["value"] for kpi in context["kpis"]}
        self.assertEqual(kpis["Overdue tasks"], 2)
        self.assertEqual({task.title for task in context["oldest_overdue"]}, {"Asked late", "Plain late"})
        self.assertEqual([(row["on_time"], row["late"]) for row in context["workload"]], [(2, 2)])

    def test_home_people_overview_and_administration(self):
        self.login(self.sara)
        self.assertEqual(self.client.get("/").context["overdue_tasks"], 2)
        figures = figures_for([self.sara.pk])[self.sara.pk]
        self.assertEqual(figures.overdue, 2)
        self.login(self.amina)
        self.assertEqual(self.client.get("/administration/").context["late_tasks"], 2)
        page = self.client.get("/administration/tasks/?state=late").context["page"]
        self.assertEqual({task.title for task in page}, {"Asked late", "Plain late"})

    def test_the_red_dates_of_the_lists(self):
        titles = ("Install the firewall", "In time", "Asked late", "Plain late")

        def red(html, title):
            """The task's line (or card): from its title up to the next task's title."""
            start = html.index(f"{title}</")
            ends = [html.find(f"{other}</", start + 1) for other in titles if other != title]
            end = min([end for end in ends if end != -1] + [start + 900])
            return "text-danger" in html[start:end]

        self.login(self.omar)
        for address in (f"/projects/{self.project.pk}/board/", f"/projects/{self.project.pk}/",
                        f"/projects/{self.project.pk}/report/", f"/people/{self.sara.pk}/"):
            html = self.client.get(address).content.decode()
            with self.subTest(address=address):
                self.assertTrue(red(html, "Asked late"))
                self.assertFalse(red(html, "In time"))
        self.assertNotContains(self.client.get(f"/tasks/{self.in_time.pk}/"), "text-danger")

    def test_the_board_after_a_move(self):
        self.login(self.omar)
        response = self.client.post(f"/tasks/{self.task.pk}/move/", {"status": "in_progress"})
        self.assertEqual(set(response.json()["overdue_ids"]), {self.asked_late.pk, self.plain_late.pk})

    def test_my_tasks(self):
        self.login(self.sara)
        sections = {key: [task.title for task in tasks] for key, _, _, tasks in self.client.get("/my-tasks/").context["sections"]}
        self.assertEqual(set(sections["overdue"]), {"Asked late", "Plain late"})
        self.assertIn("In time", sections["this_week"])  # past its due date, but not late

    def test_the_admin_panels_list(self):
        self.login(self.amina)
        changelist = self.client.get("/admin/projects/task/").context["cl"]
        late = {task.title: task.is_overdue for task in changelist.result_list}
        self.assertEqual((late["In time"], late["Asked late"]), (False, True))


class ReminderTests(LateRuleTestCase):
    def titles(self, person):
        reminder = reminder_for(User.objects.get(pk=person.pk), timezone.localdate())  # (in English)
        return {section.title: {task.title for task in section.tasks} for section in reminder["sections"]}

    def test_the_person_isnt_reminded_of_tasks_awaiting_approval(self):
        self.waiting("Due soon", asked=ago(1), due=1)
        # Not "Asked late" (late, but awaiting approval), and no "Due soon" section for the one due tomorrow
        self.assertEqual(self.titles(self.sara), {"Overdue": {"Plain late"}})

    def test_the_manager_sees_the_late_ones_of_his_projects(self):
        self.assertEqual(self.titles(self.omar), {"Late in projects you manage": {"Asked late", "Plain late"},
                                                  # (since the clean-up: every task waiting for his approval)
                                                  "Waiting for your approval": {"In time", "Asked late"}})


class QueryCountTests(LateRuleTestCase):
    """The lists that show late tasks read the history in their own query: more tasks awaiting approval, past their
    due date, add no query."""

    def count(self, address):
        with CaptureQueriesContext(connection) as captured:
            self.assertEqual(self.client.get(address).status_code, 200)
        return len(captured)

    def test_no_query_per_task(self):
        addresses = [f"/projects/{self.project.pk}/board/", f"/projects/{self.project.pk}/",
                     f"/projects/{self.project.pk}/report/", f"/projects/{self.project.pk}/export.xlsx", "/dashboard/",
                     f"/people/{self.sara.pk}/", "/administration/tasks/", "/administration/tasks/?state=late",
                     f"/administration/users/{self.sara.pk}/", "/admin/projects/task/"]
        self.login(self.amina)
        before = {address: self.count(address) for address in addresses}
        self.login(self.sara)
        before_mine = (self.count("/my-tasks/"), self.count("/"))
        for number in range(4):
            self.waiting(f"More {number}", asked=ago(number % 2 * 4 + 1))  # two in time, two late
        self.login(self.amina)
        self.assertEqual({address: self.count(address) for address in addresses}, before)
        self.login(self.sara)
        self.assertEqual((self.count("/my-tasks/"), self.count("/")), before_mine)
