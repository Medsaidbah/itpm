"""What most tests start from: a small team and one project."""

import io
from datetime import timedelta

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.utils import timezone
from PIL import Image

from accounts.models import User
from projects.models import Project, ProjectMember, Task


def days_from_today(days):
    """A date some days from today: days_from_today(-2) is the day before yesterday."""
    return timezone.localdate() + timedelta(days=days)


def picture_file(name="me.png", size=(400, 300), image_format="PNG", **info):
    """A picture, as if someone uploaded it. info: hidden details saved in a JPEG,
    like artist="Sara" (what cameras and phones write in their photos)."""
    output = io.BytesIO()
    image = Image.new("RGB", size, "teal")
    exif = image.getexif()
    if "artist" in info:
        exif[0x013B] = info["artist"]  # 0x013B = the "Artist" tag of EXIF
    image.save(output, image_format, **({"exif": exif} if image_format == "JPEG" else {}))
    return SimpleUploadedFile(name, output.getvalue(), content_type=f"image/{image_format.lower()}")


class TeamTestCase(TestCase):
    """Each test in a class built on this one starts with:
    - Amina (admin); Omar, Sara and Karim (users)
    - the project "Firewall", managed by Omar. Its team: Omar and Sara. Karim isn't in it,
      so he can't see it.
    - the task "Install the firewall" in it, assigned to Sara, due in 5 days.
    Whatever a test changes is undone after it, so tests can't disturb each other."""

    @classmethod
    def setUpTestData(cls):
        # No passwords: the tests log people in with force_login(), which is much faster
        cls.amina = User.objects.create_superuser("amina", "amina@example.com", first_name="Amina")
        cls.omar = User.objects.create_user("omar", "omar@example.com", first_name="Omar", last_name="Ali")
        cls.sara = User.objects.create_user("sara", "sara@example.com", first_name="Sara", last_name="Ben")
        cls.karim = User.objects.create_user("karim", "karim@example.com", first_name="Karim")

        cls.project = Project.objects.create(name="Firewall", manager=cls.omar, status="in_progress")
        ProjectMember.objects.create(project=cls.project, user=cls.sara)
        cls.task = Task.objects.create(project=cls.project, title="Install the firewall",
                                       assignee=cls.sara, due_date=days_from_today(5))

    def login(self, user):
        """Log this person in, without going through the login page."""
        self.client.force_login(user)

    def delete_for_good(self, item):
        """Release 1.6: only an archived project or task is deleted, by an admin. Archives it first (by Amina), then
        deletes it the way the app does (projects/archive.py)."""
        from projects.archive import archive_project, archive_task, delete_project, delete_task

        item = type(item).objects.get(pk=item.pk)
        if not item.is_archived:
            (archive_project if isinstance(item, Project) else archive_task)(item, by=self.amina)
        (delete_project if isinstance(item, Project) else delete_task)(item, by=self.amina)

    def task_form_data(self, task=None, **changes):
        """What the task form sends for a task (by default the main one), with some changes."""
        task = task or self.task
        data = {
            "title": task.title,
            "description": task.description,
            "status": task.status,
            "priority": task.priority,
            "assignee": task.assignee_id or "",
            "start_date": task.start_date or "",
            "due_date": task.due_date or "",
            "parent": task.parent_id or "",
        }
        data.update(changes)
        return data
