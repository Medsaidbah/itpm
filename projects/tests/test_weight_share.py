"""The weight as a share of the project (release 1.6, the owner's second points, item 5; projects.models.weight_share):
each task's weight over the weights of its project's tasks that count in the progress (not archived on their own,
main tasks and subtasks alike), in % with one decimal. Shown, never typed and never saved: on the task page, the task
lists of the project and task pages, beside the weight in the task form (following the weight chosen), and in the
task export."""

import html
import io
import json
import re
from decimal import Decimal

from django.db import connection
from django.test.utils import CaptureQueriesContext
from openpyxl import load_workbook

from accounts.models import User
from projects.archive import archive_project, archive_task
from projects.models import Task, weight_share

from .base import TeamTestCase


def shares_of(page):
    """The texts of the preview beside the weight, for each weight (the select's data-shares), and the one shown."""
    select = re.search(r'<select name="weight"[^>]*>', page).group(0)
    texts = json.loads(html.unescape(re.search(r'data-shares="([^"]*)"', select).group(1)))
    shown = html.unescape(re.search(r'<span class="input-group-text" id="weight-share"[^>]*>([^<]*)</span>', page).group(1))
    return texts, shown


class ShareTestCase(TeamTestCase):
    """Firewall's tasks that count weigh 8: "Install the firewall" (Medium, 2: 25%) with its subtask "Order the
    cables" (Small, 1: 12.5%), and "Write the rules" (Very large, 5: 62.5%). "Old idea" (Large, 3) is archived on its
    own: it counts in no progress, so it has no share."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        User.objects.update(language="en")
        Task.objects.filter(pk=cls.task.pk).update(weight=Task.Weight.MEDIUM)
        cls.task.refresh_from_db()
        cls.rules = Task.objects.create(project=cls.project, title="Write the rules", assignee=cls.sara,
                                        weight=Task.Weight.VERY_LARGE)
        cls.cables = Task.objects.create(project=cls.project, title="Order the cables", parent=cls.task,
                                         assignee=cls.sara)
        cls.old = Task.objects.create(project=cls.project, title="Old idea", weight=Task.Weight.LARGE)
        archive_task(cls.old, by=cls.omar)

    def page(self, person, address):
        self.login(person)
        response = self.client.get(address)
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def fresh(self, task):
        return Task.objects.get(pk=task.pk)


class RuleTests(ShareTestCase):
    def test_the_weight_over_the_weights_that_count_one_decimal(self):
        self.assertEqual(weight_share(1, 8), Decimal("12.5"))
        self.assertEqual(weight_share(1, 3), Decimal("33.3"))
        self.assertEqual(weight_share(2, 3), Decimal("66.7"))
        self.assertEqual(weight_share(1, 16), Decimal("6.3"))  # 6.25: a half goes up, as on paper
        self.assertEqual(weight_share(5, 5), Decimal("100.0"))
        self.assertIsNone(weight_share(1, 0))

    def test_main_tasks_and_subtasks_count_not_the_archived(self):
        shares = {task.title: task.share for task in Task.objects.filter(project=self.project)}
        self.assertEqual(shares, {"Install the firewall": Decimal("25.0"), "Order the cables": Decimal("12.5"),
                                  "Write the rules": Decimal("62.5"), "Old idea": None})
        # The lists' way (with_share(), in their own query) and the task's own way agree
        listed = {task.title: task.share for task in Task.objects.filter(project=self.project).with_share()}
        self.assertEqual(listed, shares)
        # Like the project's progress: its tasks still count on the pages of an archived project
        archive_project(self.project, by=self.omar)
        self.assertEqual(self.fresh(self.rules).share, Decimal("62.5"))

    def test_it_follows_the_other_tasks(self):
        archive_task(self.fresh(self.rules), by=self.omar)  # 2 and 1 left
        self.assertEqual(self.fresh(self.task).share, Decimal("66.7"))
        self.assertEqual(self.fresh(self.cables).share, Decimal("33.3"))
        Task.objects.create(project=self.project, title="More", weight=Task.Weight.LARGE)  # 2, 1 and 3
        self.assertEqual(self.fresh(self.task).share, Decimal("33.3"))
        self.assertEqual(Task.objects.create(project=self.project, title="One more").share, Decimal("14.3"))  # 1 of 7

    def test_nothing_is_saved(self):
        self.assertFalse(any(field.name in ("share", "project_weight") for field in Task._meta.get_fields()))


class PageTests(ShareTestCase):
    def test_the_task_page_beside_the_weight(self):
        page = self.page(self.sara, f"/tasks/{self.task.pk}/")
        weight = page[page.index('id="weight"'):]
        self.assertIn("Medium (2)", weight[:400])
        self.assertIn('id="share">25% of the project</div>', page)
        page = self.page(self.sara, f"/tasks/{self.rules.pk}/")
        self.assertIn('id="share">62.5% of the project</div>', page)
        # An archived task counts in no progress: its weight, no share
        page = self.page(self.omar, f"/tasks/{self.old.pk}/")
        self.assertIn("Large (3)", page)
        self.assertNotIn('id="share"', page)

    def test_the_project_task_list(self):
        page = self.page(self.sara, f"/projects/{self.project.pk}/")
        start = page.index("<th>Task</th>")
        table = page[start:page.index("</table>", start)]
        self.assertIn("<th>Weight</th>", table)
        self.assertIn('title="Medium (2)">25%</td>', table)
        self.assertIn('title="Small (1)">12.5%</td>', table)  # the subtask, under its main task
        self.assertIn('title="Very large (5)">62.5%</td>', table)
        self.assertNotIn("Old idea", table)

    def test_the_subtasks_of_the_task_page(self):
        page = self.page(self.sara, f"/tasks/{self.task.pk}/")
        start = page.index("<th>Subtask</th>")
        table = page[start:page.index("</table>", start)]
        self.assertIn("<th>Weight</th>", table)
        self.assertIn('title="Small (1)">12.5%</td>', table)

    def count(self, address):
        with CaptureQueriesContext(connection) as captured:
            self.assertEqual(self.client.get(address).status_code, 200)
        return len(captured)

    def test_no_query_per_task(self):
        def add(batch):
            for number in range(3):
                Task.objects.create(project=self.project, title=f"More {batch}{number}", weight=Task.Weight.LARGE)
                Task.objects.create(project=self.project, title=f"Sub {batch}{number}", parent=self.task)

        addresses = [f"/projects/{self.project.pk}/", f"/tasks/{self.task.pk}/",
                     f"/projects/{self.project.pk}/export.xlsx"]
        add("a")  # the project page's recent activity then shows the same kind of events before and after
        self.login(self.omar)
        before = [self.count(address) for address in addresses]
        add("b")
        self.assertEqual([self.count(address) for address in addresses], before)


class FormTests(ShareTestCase):
    def test_the_edit_form_with_the_project_s_other_tasks(self):
        texts, shown = shares_of(self.page(self.omar, f"/tasks/{self.task.pk}/edit/"))
        # The other tasks weigh 6 (5 and 1): Small 1 of 7, Medium 2 of 8, Large 3 of 9, Very large 5 of 11
        self.assertEqual(texts, {"1": "14.3% of the project", "2": "25% of the project", "3": "33.3% of the project",
                                 "5": "45.5% of the project"})
        self.assertEqual(shown, "25% of the project")  # its weight now

    def test_the_new_task_form_counts_the_new_task(self):
        texts, shown = shares_of(self.page(self.omar, f"/projects/{self.project.pk}/tasks/new/"))
        # The tasks weigh 8: Small 1 of 9, Medium 2 of 10, Large 3 of 11, Very large 5 of 13
        self.assertEqual(texts, {"1": "11.1% of the project", "2": "20% of the project", "3": "27.3% of the project",
                                 "5": "38.5% of the project"})
        self.assertEqual(shown, "11.1% of the project")  # Small, the weight a new task starts with

    def test_a_form_shown_again_keeps_the_weight_chosen(self):
        self.login(self.omar)
        response = self.client.post(f"/tasks/{self.task.pk}/edit/", self.task_form_data(title="", weight=5))
        self.assertEqual(response.status_code, 200)  # no title: the form again
        self.assertEqual(shares_of(response.content.decode())[1], "45.5% of the project")
        self.assertEqual(self.fresh(self.task).weight, Task.Weight.MEDIUM)  # nothing saved

    def test_the_page_follows_the_weight_chosen(self):
        page = self.page(self.omar, f"/tasks/{self.task.pk}/edit/")
        self.assertIn('aria-live="polite"', page[page.index('id="weight-share"') - 60:page.index('id="weight-share"') + 60])
        self.assertIn("var texts = JSON.parse(weight.dataset.shares);", page)
        self.assertIn('weight.addEventListener("change", update);', page)
        self.assertIn("share.textContent = texts[weight.value] || share.textContent;", page)


class ExportTests(ShareTestCase):
    def test_the_task_export(self):
        self.login(self.sara)
        response = self.client.get(f"/projects/{self.project.pk}/export.xlsx")
        sheet = load_workbook(io.BytesIO(response.content))["Tasks"]
        headers = [cell.value for cell in sheet[1]]
        self.assertEqual(headers[-2:], ["Weight", "Share of the project (%)"])
        rows = {row[0]: row[-2:] for row in sheet.iter_rows(min_row=2, values_only=True)}
        self.assertEqual(rows, {"Install the firewall": (2, 25), "Order the cables": (1, 12.5),
                                "Write the rules": (5, 62.5)})  # numbers, so Excel adds them up (100)


class LanguageTests(ShareTestCase):
    def test_french_and_arabic(self):
        for language, on_page, in_list, in_form, header in (
                ("fr", "62,5 % du projet", ">62,5%</td>", "62,5 % du projet", "Part du projet (%)"),
                ("ar", "62,5% من المشروع", ">62,5%</td>", "62,5% من المشروع", "الحصة من المشروع (%)")):
            with self.subTest(language=language):
                User.objects.filter(pk__in=[self.omar.pk, self.sara.pk]).update(language=language)
                self.assertIn(on_page, self.page(self.sara, f"/tasks/{self.rules.pk}/"))
                self.assertIn(in_list, self.page(self.sara, f"/projects/{self.project.pk}/"))
                self.assertEqual(shares_of(self.page(self.omar, f"/tasks/{self.rules.pk}/edit/"))[1], in_form)
                sheet = load_workbook(io.BytesIO(
                    self.client.get(f"/projects/{self.project.pk}/export.xlsx").content)).worksheets[1]
                self.assertEqual(sheet.cell(row=1, column=sheet.max_column).value, header)
