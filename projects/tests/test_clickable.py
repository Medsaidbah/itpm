"""What can be clicked (release 1.6): a row or a card that opens a page carries its address (data-href, opened by one
script of the page frame), the Dashboard's numbers and workload open the lists they count, names link to people's
pages only for the people who may open them, and every list row points to a page the viewer may open."""

import re

from accounts.models import User
from projects.models import Project, ProjectMember, Task, Ticket

from .base import TeamTestCase, days_from_today


class ClickableTests(TeamTestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        User.objects.update(language="en")
        cls.late = Task.objects.create(project=cls.project, title="Late one", assignee=cls.sara,
                                       due_date=days_from_today(-3))

    def html(self, person, address):
        self.login(person)
        return self.client.get(address).content.decode()

    def test_rows_open_their_page(self):
        cases = [
            (self.omar, "/projects/", f'data-href="/projects/{self.project.pk}/"'),
            (self.omar, f"/projects/{self.project.pk}/", f'data-href="/tasks/{self.task.pk}/"'),
            (self.sara, "/tasks/", f'data-href="/tasks/{self.task.pk}/"'),
            (self.sara, "/my-tasks/", f'data-href="/tasks/{self.task.pk}/"'),
            (self.sara, "/", f'data-href="/tasks/{self.task.pk}/"'),
            (self.amina, "/dashboard/", f'data-href="/tasks/{self.late.pk}/"'),
        ]
        for person, address, expected in cases:
            with self.subTest(address=address):
                self.assertIn(expected, self.html(person, address))
        ticket = Ticket.objects.create(title="A printer", opened_by=self.sara)
        self.assertIn(f'data-href="/tickets/{ticket.pk}/"', self.html(self.sara, "/tickets/"))
        self.assertIn(f'data-href="/tickets/{ticket.pk}/"', self.html(self.amina, "/tickets/queue/"))
        self.assertIn('document.addEventListener("click"', self.html(self.sara, "/"))  # the one script

    def test_the_dashboard_numbers_open_what_they_count(self):
        self.login(self.amina)
        response = self.client.get("/dashboard/")
        kpis = {kpi["label"]: kpi for kpi in response.context["kpis"]}
        self.assertEqual(kpis["Late projects"]["url"], "/projects/?status=late")
        self.assertEqual(kpis["Overdue tasks"]["url"], "/tasks/?state=late&projects=active")
        self.assertContains(response, 'href="/tasks/?state=late&amp;projects=active" class="card card-sm card-link')
        # The number and the list agree
        self.login(self.amina)
        listed = self.client.get(kpis["Overdue tasks"]["url"]).context["controls"].page.paginator.count
        self.assertEqual(listed, kpis["Overdue tasks"]["value"])
        listed = self.client.get(kpis["Open tasks"]["url"]).context["controls"].page.paginator.count
        self.assertEqual(listed, kpis["Open tasks"]["value"])
        workload = response.context["workload"]
        self.assertEqual(workload[0]["url"], f"/tasks/?assignee={self.sara.pk}&projects=active")
        self.assertContains(response, "location.href = workload[elements[0].index].url")

    def test_names_link_only_for_the_people_who_may_open_them(self):
        lina = User.objects.create_user("lina", first_name="Lina", language="en")
        other = Project.objects.create(name="Other", manager=lina)
        ProjectMember.objects.create(project=other, user=self.sara)
        page = self.html(self.omar, "/projects/")  # Omar sees Firewall only: his own name is a link
        self.assertIn(f'href="/people/{self.omar.pk}/"', page)
        page = self.html(self.sara, "/projects/")  # Sara sees Lina's project: Lina is her teammate there
        self.assertIn(f'href="/people/{lina.pk}/"', page)
        project_page = self.html(self.sara, f"/projects/{self.project.pk}/")
        self.assertIn(f'href="/people/{self.omar.pk}/"', project_page)  # the manager's name

    def test_the_late_tasks_number_of_a_project(self):
        page = self.html(self.omar, f"/projects/{self.project.pk}/")
        self.assertIn(f'href="/tasks/?project={self.project.pk}&amp;state=late"', page)
        self.login(self.omar)
        listed = self.client.get(f"/tasks/?project={self.project.pk}&state=late").context["controls"].page.paginator.count
        self.assertEqual(listed, 1)

    def test_every_row_link_opens_for_the_viewer(self):
        for person, address in ((self.sara, "/tasks/"), (self.sara, "/my-tasks/"), (self.omar, "/projects/"),
                                (self.amina, "/dashboard/")):
            self.login(person)
            for target in set(re.findall(r'data-href="([^"]+)"', self.client.get(address).content.decode())):
                with self.subTest(person=person.username, target=target):
                    self.assertEqual(self.client.get(target.replace("&amp;", "&")).status_code, 200)
