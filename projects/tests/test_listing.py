"""Filter, sort and group a list (release 1.6, projects/listing.py): the Tasks page, the project list (and its export)
and the ticket queue. A filter only narrows what the viewer may see, its choices come from it, wrong values are
ignored, and a page needs no query per row."""

import io

from django.db import connection
from django.test.utils import CaptureQueriesContext
from openpyxl import load_workbook

from accounts.models import User
from projects.archive import archive_task
from projects.models import Project, ProjectMember, Task, Ticket

from .base import TeamTestCase, days_from_today


class ListingTestCase(TeamTestCase):
    """Firewall (Omar's): Sara's "Install the firewall", Lina's "Cables" (high, late), a done "Survey" and a milestone.
    Wi-Fi (Karim's, Sara not in it): "Antennas"."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        User.objects.update(language="en")
        cls.lina = User.objects.create_user("lina", first_name="Lina", language="en")
        ProjectMember.objects.create(project=cls.project, user=cls.lina)
        cls.cables = Task.objects.create(project=cls.project, title="Cables", assignee=cls.lina, priority="high",
                                         due_date=days_from_today(-2))
        cls.survey = Task.objects.create(project=cls.project, title="Survey", status="done")
        cls.launch = Task.objects.create(project=cls.project, title="Launch", is_milestone=True,
                                         due_date=days_from_today(20))
        cls.wifi = Project.objects.create(name="Wi-Fi", manager=cls.karim, kind="external")
        cls.antennas = Task.objects.create(project=cls.wifi, title="Antennas", assignee=cls.karim)

    def titles(self, address, person=None):
        self.login(person or self.sara)
        controls = self.client.get(address).context["controls"]
        return [row.title if hasattr(row, "title") else row.name for _, rows in controls.grouped for row in rows]


class TaskListTests(ListingTestCase):
    def test_only_what_the_person_sees_never_archived_open_by_default(self):
        old = Task.objects.create(project=self.project, title="Old", assignee=self.sara)
        archive_task(old, by=self.omar)
        self.assertEqual(set(self.titles("/tasks/")), {"Install the firewall", "Cables", "Launch"})  # open ones
        self.assertEqual(set(self.titles("/tasks/?state=all")), {"Install the firewall", "Cables", "Launch", "Survey"})
        self.assertIn("Antennas", self.titles("/tasks/", self.amina))
        self.assertIn("Antennas", self.titles("/tasks/", self.karim))
        self.assertNotIn("Antennas", self.titles("/tasks/?state=all"))

    def test_each_filter(self):
        cases = {
            "/tasks/?state=late": {"Cables"},
            "/tasks/?state=done": {"Survey"},
            f"/tasks/?assignee={self.lina.pk}": {"Cables"},
            "/tasks/?assignee=none": {"Launch"},
            "/tasks/?priority=high": {"Cables"},
            "/tasks/?status=todo": {"Install the firewall", "Cables", "Launch"},
            "/tasks/?due=later": {"Launch"},
            "/tasks/?due=week": {"Install the firewall"},
            "/tasks/?milestone=yes": {"Launch"},
            "/tasks/?q=cab": {"Cables"},
            f"/tasks/?project={self.project.pk}&state=all": {"Install the firewall", "Cables", "Launch", "Survey"},
        }
        for address, expected in cases.items():
            with self.subTest(address=address):
                self.assertEqual(set(self.titles(address)), expected)

    def test_choices_come_from_what_the_person_sees_and_wrong_values_are_ignored(self):
        self.login(self.sara)
        controls = self.client.get("/tasks/").context["controls"]
        choices = {one.name: dict(options) for one, _value, options in controls.filter_choices}
        self.assertNotIn(str(self.wifi.pk), choices["project"])
        self.assertNotIn(str(self.karim.pk), choices["assignee"])
        self.assertIn(str(self.lina.pk), choices["assignee"])
        # Karim's Wi-Fi asked by its number: not one of Sara's choices, so nothing is filtered (and nothing leaks)
        self.assertEqual(set(self.titles(f"/tasks/?project={self.wifi.pk}")), {"Install the firewall", "Cables", "Launch"})
        self.assertEqual(self.client.get("/tasks/?sort=nonsense&group=nonsense&state=nonsense").status_code, 200)

    def test_sort_both_ways_and_group(self):
        self.assertEqual(self.titles("/tasks/?sort=title"), ["Cables", "Install the firewall", "Launch"])
        self.assertEqual(self.titles("/tasks/?sort=-title"), ["Launch", "Install the firewall", "Cables"])
        self.assertEqual(self.titles("/tasks/?sort=priority")[0], "Cables")  # high before medium
        self.login(self.sara)
        controls = self.client.get("/tasks/?group=assignee&state=all").context["controls"]
        groups = {title: [task.title for task in rows] for title, rows in controls.grouped}
        self.assertEqual(groups["Lina"], ["Cables"])
        self.assertEqual(groups["Sara Ben"], ["Install the firewall"])
        self.assertEqual(sorted(groups["Unassigned"]), ["Launch", "Survey"])
        html = self.client.get("/tasks/?group=assignee").content.decode()
        self.assertIn('class="list-group-row"', html)
        self.assertIn("sort=title", html)  # a column title sorts by it

    def test_the_links_keep_the_choices(self):
        self.login(self.sara)
        controls = self.client.get("/tasks/?priority=high&group=status&sort=-due").context["controls"]
        self.assertIn("priority=high", controls.headers["title"].url)
        self.assertIn("group=status", controls.headers["title"].url)
        removals = {name: url for name, _value, url in controls.removals}
        self.assertNotIn("priority=", removals["Priority"])

    def test_no_query_per_row_and_pages(self):
        def count():
            with CaptureQueriesContext(connection) as captured:
                self.client.get("/tasks/?group=project&state=all")
            return len(captured)

        self.login(self.sara)
        before = count()
        for number in range(60):
            Task.objects.create(project=self.project, title=f"More {number}", assignee=self.lina)
        self.assertEqual(count(), before)
        controls = self.client.get("/tasks/").context["controls"]
        self.assertEqual(len(controls.page.object_list), 50)
        self.assertTrue(controls.next_url)

    def test_the_project_page_links_to_its_tasks(self):
        self.login(self.omar)
        self.assertContains(self.client.get(f"/projects/{self.project.pk}/"),
                            f"/tasks/?project={self.project.pk}&amp;state=all&amp;group=status")

    def test_in_french_and_arabic(self):
        for language, words in (("fr", ("Toutes les tâches des projets", "Grouper par")),
                                ("ar", ("كل مهام المشاريع", "التجميع حسب"))):
            with self.subTest(language=language):
                User.objects.filter(pk=self.sara.pk).update(language=language)
                self.login(self.sara)
                page = self.client.get("/tasks/")
                for word in words:
                    self.assertContains(page, word)


class ProjectListTests(ListingTestCase):
    def test_filters_sorts_groups_and_the_export_follows(self):
        self.login(self.amina)
        self.assertEqual(self.titles(f"/projects/?status=all&manager={self.karim.pk}", self.amina), ["Wi-Fi"])
        self.assertEqual(self.titles("/projects/?status=all&kind=external", self.amina), ["Wi-Fi"])
        self.assertEqual(self.titles("/projects/?status=all&sort=name", self.amina), ["Firewall", "Wi-Fi"])
        self.assertEqual(self.titles("/projects/?status=all&sort=-name", self.amina), ["Wi-Fi", "Firewall"])
        controls = self.client.get("/projects/?status=all&group=manager").context["controls"]
        self.assertEqual([title for title, _rows in controls.grouped], ["Karim", "Omar Ali"])
        response = self.client.get("/projects/export.xlsx?status=all&kind=external")
        names = [row[0] for row in load_workbook(io.BytesIO(response.content)).active.iter_rows(min_row=2, values_only=True)]
        self.assertEqual(names, ["Wi-Fi"])

    def test_the_manager_choices_are_only_visible_projects(self):
        self.login(self.sara)
        controls = self.client.get("/projects/").context["controls"]
        managers = dict(next(options for one, _v, options in controls.filter_choices if one.name == "manager"))
        self.assertNotIn(str(self.karim.pk), managers)


class TicketQueueTests(ListingTestCase):
    def test_filters_and_groups(self):
        Ticket.objects.create(title="Printer", opened_by=self.sara)
        Ticket.objects.create(title="Screen", opened_by=self.lina, status="closed", close_reason="Done elsewhere")
        self.assertEqual(self.titles("/tickets/queue/", self.amina), ["Printer"])  # open ones to handle
        self.assertEqual(set(self.titles("/tickets/queue/?state=all", self.amina)), {"Printer", "Screen"})
        self.assertEqual(self.titles(f"/tickets/queue/?state=all&opened_by={self.lina.pk}", self.amina), ["Screen"])
        self.assertEqual(self.titles("/tickets/queue/?state=all&q=print", self.amina), ["Printer"])
        self.login(self.amina)
        controls = self.client.get("/tickets/queue/?state=all&group=status").context["controls"]
        self.assertEqual([title for title, _rows in controls.grouped], ["Closed", "Open"])
