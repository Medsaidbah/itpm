import os
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import BooleanField, Case, Count, DateTimeField, Exists, F, OuterRef, Q, Subquery, Sum, Value, When
from django.db.models.functions import Coalesce, TruncDate
from django.db.models.lookups import LessThanOrEqual
from django.db.models.signals import post_delete
from django.dispatch import receiver
from django.urls import reverse
from django.utils import timezone
from django.utils.functional import cached_property
from django.utils.timesince import timesince
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from simple_history.models import HistoricalRecords

from .previews import HEAD_SIZE, PDF, preview_type
from .schedule import schedule_of


class Priority(models.TextChoices):
    LOW = "low", gettext_lazy("Low")
    MEDIUM = "medium", gettext_lazy("Medium")
    HIGH = "high", gettext_lazy("High")
    CRITICAL = "critical", gettext_lazy("Critical")


# Badge colors shown on the pages (these are Tabler color names)
# Only the priorities that need attention are coloured: low and medium (the most common) stay grey
PRIORITY_COLORS = {"low": "secondary", "medium": "secondary", "high": "orange", "critical": "red"}


class ProjectQuerySet(models.QuerySet):
    def not_archived(self):
        """Release 1.6: the projects that aren't archived (every list, count and figure starts from these)."""
        return self.filter(archived_at__isnull=True)

    def archived(self):
        return self.filter(archived_at__isnull=False)

    def with_task_counts(self):
        """Count every project's tasks in one database query, so long lists stay fast.
        Release 1.6: tasks archived on their own don't count (a task of an archived project still does, on that
        project's own read-only pages)."""
        kept = Q(tasks__archived_at__isnull=True)
        done = Q(tasks__status=Task.Status.DONE) & kept
        due = Q(tasks__due_date__lt=timezone.localdate()) & kept
        # Release 1.6: the late tasks follow the one rule of late_tasks() (a task awaiting approval may not be late),
        # counted in a subquery of the same query
        late = Task.objects.filter(late_tasks(), project=OuterRef("pk")).order_by().values("project")
        return self.annotate(
            task_total=Count("tasks", filter=kept),
            task_done=Count("tasks", filter=done),
            task_overdue=Coalesce(Subquery(late.annotate(count=Count("pk")).values("count")[:1]), 0),
            # For the schedule (projects/schedule.py): tasks with a due date, and tasks due before today
            task_dated=Count("tasks", filter=Q(tasks__due_date__isnull=False) & kept),
            task_due=Count("tasks", filter=due),
            # Release 1.4: the weights behind the progress and the expected progress (with every weight at 1,
            # these are the counts above, so nothing changes until someone gives a task another weight)
            weight_total=Coalesce(Sum("tasks__weight", filter=kept), 0),
            weight_done=Coalesce(Sum("tasks__weight", filter=done), 0),
            weight_due=Coalesce(Sum("tasks__weight", filter=due), 0),
        )

    # ----- The project list's extra filters, also counted by the home page's cards (release 1.1) -----
    # Each one only keeps open projects (planned, in progress, on hold), never cancelled or completed ones.

    def late(self):
        """The end date has passed, but the project isn't finished (Project.is_overdue)."""
        return self.not_archived().filter(status__in=Project.ACTIVE_STATUSES, end_date__lt=timezone.localdate())

    def behind_schedule(self):
        """Behind schedule and not late (Project.delay == "behind": late is the stronger signal).
        The schedule is worked out in Python from the counts of with_task_counts(): one query for all."""
        measured = self.not_archived().filter(
            status__in=[Project.Status.PLANNED, Project.Status.IN_PROGRESS]).with_task_counts()
        return self.filter(pk__in=[project.pk for project in measured if project.delay == "behind"])

    def with_blocked_task(self):
        """Open projects with at least one blocked task (or subtask)."""
        blocked = Task.objects.filter(status=Task.Status.BLOCKED, archived_at__isnull=True).values("project")
        return self.not_archived().filter(status__in=Project.ACTIVE_STATUSES, pk__in=blocked)

    def visible_to(self, user):
        """The projects this person can see and open: all of them for admins;
        for everyone else, the projects they manage or whose team they are in.
        This is the only place the rule is written: every page, export and download uses it."""
        if not user.is_authenticated:
            return self.none()  # nobody logged in: nothing (the pages ask to log in first anyway)
        if user.sees_everything:  # admins and executives (release 1.2)
            return self
        in_team = ProjectMember.objects.filter(user=user).values("project")
        return self.filter(Q(manager=user) | Q(pk__in=in_team))

    def people(self):
        """Everyone in the teams of these projects: their managers and their members."""
        return get_user_model().objects.filter(
            Q(pk__in=self.values("manager")) | Q(pk__in=ProjectMember.objects.filter(project__in=self).values("user"))
        )


class Project(models.Model):
    class Kind(models.TextChoices):  # release 1.3
        INTERNAL = "internal", gettext_lazy("Internal")
        EXTERNAL = "external", gettext_lazy("External")
        UNSPECIFIED = "unspecified", gettext_lazy("Not specified")

    class Status(models.TextChoices):
        PLANNED = "planned", gettext_lazy("Planned")
        IN_PROGRESS = "in_progress", gettext_lazy("In progress")
        ON_HOLD = "on_hold", gettext_lazy("On hold")
        COMPLETED = "completed", gettext_lazy("Completed")
        CANCELLED = "cancelled", gettext_lazy("Cancelled")

    # Projects that aren't finished yet
    ACTIVE_STATUSES = [Status.PLANNED, Status.IN_PROGRESS, Status.ON_HOLD]
    STATUS_COLORS = {
        "planned": "purple",
        "in_progress": "blue",
        "on_hold": "yellow",
        "completed": "green",
        "cancelled": "secondary",
    }

    name = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PLANNED)
    priority = models.CharField(max_length=20, choices=Priority.choices, default=Priority.MEDIUM)
    start_date = models.DateField(null=True, blank=True)
    end_date = models.DateField(null=True, blank=True)
    # Anyone whose account is active can manage a project (only admins choose who)
    manager = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="managed_projects",
        limit_choices_to={"is_active": True},
    )
    # The team: the people who work on the project, besides its manager.
    # Each line of the team is a ProjectMember (below), which also remembers who added the person.
    members = models.ManyToManyField(
        settings.AUTH_USER_MODEL,
        through="ProjectMember",
        through_fields=("project", "user"),
        related_name="member_projects",
        blank=True,
    )
    # Release 1.3: the type of project, its external partner, and its budget (whole MRU, see format_mru).
    # The type and the partner are seen by everyone who sees the project; the budget only by the people of
    # can_see_budget(), and changed by those of can_change_budget().
    # db_default: the database keeps the default too, so an older version of the app (which doesn't know these
    # columns) can still create and save projects if MTNIMA ever goes back to it
    kind = models.CharField(max_length=20, choices=Kind.choices, default=Kind.UNSPECIFIED, db_default=Kind.UNSPECIFIED)
    partner = models.CharField(max_length=200, blank=True, default="", db_default="")  # only external projects (see clean)
    budget = models.PositiveBigIntegerField(null=True, blank=True)
    # Release 1.6: once the option "Approval before done". No longer read or shown: the owner's second points
    # (2026-12-08) made approval mandatory in every project (projects/approval.py). The column stays, because a
    # migration never deletes data; db_default, like above, so an older version can still create projects.
    requires_approval = models.BooleanField(default=False, db_default=False)
    # Release 1.6: archived instead of deleted (projects/archive.py). Empty: not archived. Nullable, so an older version
    # of the app can still create projects after the migration (they aren't archived).
    archived_at = models.DateTimeField(null=True, blank=True, editable=False, default=None, db_default=None)
    archived_by = models.ForeignKey(  # becomes empty if that account is ever deleted
        settings.AUTH_USER_MODEL, null=True, blank=True, editable=False, on_delete=models.SET_NULL, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    # Adds with_task_counts() to Project.objects
    objects = ProjectQuerySet.as_manager()

    # Records every change: what changed, who changed it, and when
    history = HistoricalRecords()

    # Not saved in the database. The pages set saved_by to the person saving the project;
    # after saving, kept_in_team is the previous manager when they were just kept in the team.
    saved_by = None
    kept_in_team = None

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        # Who managed the project before this save (nobody for a new project)
        previous_manager_id = (
            Project.objects.filter(pk=self.pk).values_list("manager_id", flat=True).first() if self.pk else None
        )
        super().save(*args, **kwargs)
        self.__dict__.pop("_co_manager_ids", None)  # forget what was remembered about co-managers

        # A new manager: the previous one stays in the team, as a member, so they keep their access.
        # It's done here so that every way of changing the manager does it (pages, admin panel...).
        self.kept_in_team = None
        if previous_manager_id and previous_manager_id != self.manager_id:
            previous_manager = get_user_model().objects.get(pk=previous_manager_id)
            if self.add_to_team(previous_manager, added_by=self.saved_by):
                self.kept_in_team = previous_manager
            # The new manager is the manager itself now: a co-manager mark from before no longer applies,
            # so it doesn't come back if they are replaced later.
            self.memberships.filter(user_id=self.manager_id, is_manager=True).update(is_manager=False)

    def get_absolute_url(self):
        """The address of this project's page."""
        return reverse("project_detail", args=[self.pk])

    @property
    def is_archived(self):
        """Release 1.6: an archived project is read-only (projects/archive.py)."""
        return self.archived_at is not None

    def co_manager_ids(self):
        """The people the manager gave the manager role to (Step 21). One database query per project object."""
        if "_co_manager_ids" not in self.__dict__:
            co_managers = self.memberships.filter(is_manager=True).exclude(user_id=self.manager_id)
            self._co_manager_ids = set(co_managers.values_list("user_id", flat=True))
        return self._co_manager_ids

    def is_co_manager(self, user):
        """This person is a team member who was given the manager role."""
        return user.pk in self.co_manager_ids()

    def can_see_budget(self, user):
        """Who sees the budget (release 1.3): admins, executives, the manager and the co-managers.
        The other people of the team never see it, anywhere. The only place the rule is written."""
        return user.sees_everything or user.pk == self.manager_id or self.is_co_manager(user)

    def can_change_budget(self, user):
        """Who changes the budget: admins and the project's manager (co-managers only see it)."""
        return not self.is_archived and (user.is_admin or user.pk == self.manager_id)

    def can_approve(self, user):
        """Release 1.6: who approves a task awaiting approval, or sends it back: admins, the manager and the
        co-managers (the people who can edit the project). The only place the rule is written."""
        return self.can_edit(user)

    def can_edit(self, user):
        """Who may change this project, its tasks and its team: admins, the project's manager
        and the co-managers (team members the manager gave the manager role to).
        This is the only place the rule is written, so it's easy to change later.
        Release 1.6: nobody changes an archived project (projects/archive.py)."""
        return not self.is_archived and (user.is_admin or user.pk == self.manager_id or self.is_co_manager(user))

    def can_give_manager_role(self, user):
        """Who may give the manager role to a team member, or take it away: admins and the project's
        own manager. A co-manager can't do it to others (they may only give up their own role)."""
        return not self.is_archived and (user.is_admin or user.pk == self.manager_id)

    def can_manage_team(self, user):
        """Who may add people to the team and remove them: the same people who can edit the project."""
        return self.can_edit(user)

    def can_change_manager(self, user):
        """Who may choose the project's manager: admins only."""
        return user.is_admin and not self.is_archived

    def members_besides_manager(self):
        """The team without its manager, by name. Uses the members fetched with prefetch_related("members")
        when a list of projects did that, so a long list needs no query per project."""
        return sorted(
            (person for person in self.members.all() if person.pk != self.manager_id),
            key=lambda person: str(person).lower(),
        )

    def team(self):
        """Everyone in the team: the manager first, then the members by name."""
        return [self.manager] + self.members_besides_manager()

    def team_queryset(self):
        """The people in the team (the manager and the members), as a database query."""
        return get_user_model().objects.filter(
            Q(pk=self.manager_id) | Q(pk__in=self.memberships.values("user"))
        )

    def add_to_team(self, user, added_by=None):
        """Puts this person in the team, if they aren't in it already.
        Returns True if they were added, False if they were in the team already."""
        if user.pk == self.manager_id:
            return False  # the manager is always part of the team
        _, added = self.memberships.get_or_create(user=user, defaults={"added_by": added_by})
        return added

    def open_tasks_of(self, user):
        """This person's tasks in this project that aren't done yet (release 1.6: not the archived ones)."""
        return self.tasks.filter(assignee=user, archived_at__isnull=True).exclude(status=Task.Status.DONE)

    def clean(self):
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValidationError({"end_date": _("The end date can't be before the start date.")})
        # Only an external project has a partner: saved as another type, no old name is left behind
        if self.kind != self.Kind.EXTERNAL:
            self.partner = ""

    @property
    def progress(self):
        """Percentage of this project's work that is done (0 to 100), weighted (release 1.4): the weights of the
        done tasks over the weights of all its tasks. With every weight at 1, it is the share of done tasks."""
        if hasattr(self, "weight_total"):
            # The weights were already added up by with_task_counts()
            total, done = self.weight_total, self.weight_done
        else:
            weights = self.tasks.filter(archived_at__isnull=True).aggregate(  # (release 1.6: not the archived)
                total=Coalesce(Sum("weight"), 0), done=Coalesce(Sum("weight", filter=Q(status=Task.Status.DONE)), 0))
            total, done = weights["total"], weights["done"]
        if total == 0:
            return 0
        return round(done * 100 / total)

    @cached_property
    def schedule(self):
        """Expected vs actual progress, or None when the project isn't measured (see projects/schedule.py)."""
        return schedule_of(self)

    @property
    def delay(self):
        """What the lists highlight: "late" (red), "behind" (behind schedule, orange) or None.
        Late is the stronger signal: a project that is both is only shown as late."""
        if self.is_overdue:
            return "late"
        if self.schedule and self.schedule.is_behind:
            return "behind"
        return None

    @property
    def is_overdue(self):
        """The end date has passed, but the project isn't finished."""
        return (
            self.end_date is not None
            and self.status in self.ACTIVE_STATUSES
            and self.end_date < timezone.localdate()
        )

    @property
    def status_color(self):
        return self.STATUS_COLORS.get(self.status, "secondary")

    @property
    def priority_color(self):
        return PRIORITY_COLORS.get(self.priority, "secondary")


class ProjectMember(models.Model):
    """One person in a project's team. The project's manager is always part of the team
    (through Project.manager), so the manager doesn't need a line here. When a member becomes
    the manager, their line just stays: it's ignored while they are the manager."""

    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="memberships")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="memberships")
    added_at = models.DateTimeField(auto_now_add=True)
    # Who added this person (empty for the teams that Step 16a filled in by itself)
    added_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )

    # The manager can give the manager role to a team member (Step 21): they get the same rights
    # (edit the project, its tasks and its team). The project keeps one main manager (Project.manager).
    is_manager = models.BooleanField(default=False)

    # Remembers who added or removed whom, and when
    history = HistoricalRecords()

    class Meta:
        # A person is in a team only once
        constraints = [models.UniqueConstraint(fields=["project", "user"], name="unique_project_member")]

    def __str__(self):
        return _("%(person)s in %(project)s") % {"person": self.user, "project": self.project}


def people_visible_to(user):
    """The people whose profile (email, phone, picture, projects) this person can see:
    everyone for admins; for everyone else, themselves and the people they share a project with."""
    User = get_user_model()
    if not user.is_authenticated:
        return User.objects.none()
    if user.sees_everything:
        return User.objects.all()
    teammates = Project.objects.visible_to(user).people().values("pk")
    return User.objects.filter(Q(pk=user.pk) | Q(pk__in=teammates))


def active_people(tasks, leave_out=None):
    """Release 1.6: the people these tasks are assigned to, each once, sorted by name. Only active accounts, and
    never `leave_out` (the task's own responsible person, shown first on their own)."""
    people = {}
    for task in tasks:
        person = task.assignee
        if person is not None and person.is_active and (leave_out is None or person.pk != leave_out.pk):
            people[person.pk] = person
    return sorted(people.values(), key=lambda person: str(person).lower())


def awaiting_start(task="pk"):
    """When approval was asked (release 1.6): the start of the task's current stretch in "Awaiting approval", read
    from its history (saves while it waits, like a new due date, don't restart it). An SQL expression, so a list
    reads it in its own query; None when the task isn't awaiting approval. task: the task's id in the outer query.
    The one history read behind the done date of an approved task and the late rule (late_tasks)."""
    history = Task.history.model
    later_change = history.objects.filter(id=OuterRef("id"), history_date__gt=OuterRef("history_date")).exclude(
        status=Task.Status.AWAITING)
    stretch = history.objects.filter(id=OuterRef(task), status=Task.Status.AWAITING).filter(~Exists(later_change))
    return Subquery(stretch.order_by("history_date").values("history_date")[:1], output_field=DateTimeField())


def late_tasks(today=None):
    """The one rule for "late" (a Q for Task queries): not done, and due before today. Release 1.6: a task awaiting
    approval is late only if approval was asked after its due date (asked on the due date is in time, like the "done
    on time" figure). The history is only read for the tasks awaiting approval whose due date has passed.
    today: the day to judge on (the daily reminder gives it); the local today by default."""
    asked_in_time = LessThanOrEqual(TruncDate(awaiting_start()), F("due_date"))
    still_late = Case(
        When(status=Task.Status.AWAITING,
             then=Case(When(asked_in_time, then=Value(False)), default=Value(True), output_field=BooleanField())),
        default=Value(True), output_field=BooleanField())
    # Release 1.6: an archived task, or a task of an archived project, is never late
    not_archived = Q(archived_at__isnull=True, project__archived_at__isnull=True)
    return Q(due_date__lt=today or timezone.localdate()) & ~Q(status=Task.Status.DONE) & not_archived & Q(still_late)


def weight_share(weight, total):
    """A task's share of its project's weight, in % with one decimal (release 1.6, the owner's second points): its
    weight over `total`, the weights of the project's tasks that count in its progress (Project.progress: every task
    not archived on its own, main tasks and subtasks alike). Shown, never saved. None when nothing counts."""
    if not total:
        return None
    return (Decimal(weight * 100) / Decimal(total)).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)


class TaskQuerySet(models.QuerySet):
    def not_archived(self):
        """Release 1.6: the tasks that aren't archived, of projects that aren't archived (the lists of work across
        projects start from these: My tasks, the Dashboard, the reminder...)."""
        return self.filter(archived_at__isnull=True, project__archived_at__isnull=True)

    def archived(self):
        """Archived on their own, or in an archived project."""
        return self.filter(Q(archived_at__isnull=False) | Q(project__archived_at__isnull=False))

    def late(self, today=None):
        """The late tasks (late_tasks())."""
        return self.filter(late_tasks(today))

    def with_lateness(self):
        """Adds is_late to each task (late_tasks()), in the same query, for the lists that show late tasks in red."""
        return self.annotate(is_late=Case(When(late_tasks(), then=Value(True)), default=Value(False),
                                          output_field=BooleanField()))

    def with_share(self):
        """Release 1.6: adds project_weight to each task, the weights of its project's tasks that count in the
        progress (weight_share()), in the same query, for the lists that show Task.share."""
        counted = (Task.objects.filter(project=OuterRef("project"), archived_at__isnull=True).order_by()
                   .values("project").annotate(total=Sum("weight")).values("total")[:1])
        return self.annotate(project_weight=Coalesce(Subquery(counted), 0, output_field=models.IntegerField()))

    def visible_to(self, user):
        """The tasks of the projects this person can see (see ProjectQuerySet.visible_to)."""
        if user.is_authenticated and user.sees_everything:
            return self
        return self.filter(project__in=Project.objects.visible_to(user))


class Task(models.Model):
    class Status(models.TextChoices):
        TODO = "todo", gettext_lazy("To do")
        IN_PROGRESS = "in_progress", gettext_lazy("In progress")
        BLOCKED = "blocked", gettext_lazy("Blocked")
        # Release 1.6: finished by its person, waiting for a manager's approval (in every project). Still
        # an open task everywhere (not done, counted in no progress, late when its due date is past).
        AWAITING = "awaiting_approval", gettext_lazy("Awaiting approval")
        DONE = "done", gettext_lazy("Done")

    STATUS_COLORS = {"todo": "secondary", "in_progress": "blue", "blocked": "red", "awaiting_approval": "purple",
                     "done": "green"}

    class Weight(models.IntegerChoices):  # release 1.4
        SMALL = 1, gettext_lazy("Small (1)")
        MEDIUM = 2, gettext_lazy("Medium (2)")
        LARGE = 3, gettext_lazy("Large (3)")
        VERY_LARGE = 5, gettext_lazy("Very large (5)")

    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="tasks")
    # Filled in only for subtasks: points to the main task
    parent = models.ForeignKey(
        "self", on_delete=models.CASCADE, null=True, blank=True, related_name="subtasks"
    )
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.TODO)
    priority = models.CharField(max_length=20, choices=Priority.choices, default=Priority.MEDIUM)
    assignee = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="tasks",
        limit_choices_to={"is_active": True},
    )
    start_date = models.DateField(null=True, blank=True)
    due_date = models.DateField(null=True, blank=True)
    is_milestone = models.BooleanField(default=False)
    # Release 1.4: how much this task counts in its project's progress. db_default: an older version of the app,
    # which doesn't know the column, can still create tasks if MTNIMA ever goes back to it.
    weight = models.PositiveSmallIntegerField(choices=Weight.choices, default=Weight.SMALL, db_default=Weight.SMALL)
    # Tasks that must be finished before this one can start
    depends_on = models.ManyToManyField(
        "self", symmetrical=False, blank=True, related_name="blocking"
    )
    completed_at = models.DateTimeField(null=True, blank=True, editable=False)
    # Release 1.6: archived instead of deleted (projects/archive.py), like the projects
    archived_at = models.DateTimeField(null=True, blank=True, editable=False, default=None, db_default=None)
    archived_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, editable=False, on_delete=models.SET_NULL, related_name="+"
    )
    position = models.PositiveIntegerField(default=0)  # order on the Kanban board
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    # Adds visible_to() to Task.objects
    objects = TaskQuerySet.as_manager()

    history = HistoricalRecords()

    # Not saved in the database. The pages set saved_by to the person saving the task;
    # after saving, joined_team says if the task's person was just put in the team (see save()).
    saved_by = None
    joined_team = False

    class Meta:
        ordering = ["position", "due_date", "id"]

    def __str__(self):
        return self.title

    def get_absolute_url(self):
        """The address of this task's page."""
        return reverse("task_detail", args=[self.pk])

    @property
    def is_archived(self):
        """Release 1.6: archived on its own or with its project; then read-only (projects/archive.py)."""
        return self.archived_at is not None or self.project.is_archived

    def can_edit(self, user):
        """Who may create, edit and delete tasks: the people who can edit the project (never an archived task)."""
        return self.archived_at is None and self.project.can_edit(user)

    def people_on_task(self):
        """Release 1.6: (responsible, others) for the "People on this task" box. Responsible: the task's assignee
        (None when nobody, or a deactivated account). Others: the people of its subtasks; for a subtask, the main
        task's assignee and the people of its sibling subtasks. Each once, active accounts only. They are all in
        the project's team, so whoever sees the task already sees them in the project."""
        responsible = self.assignee if self.assignee is not None and self.assignee.is_active else None
        # (release 1.6: archived subtasks aren't shown, unless this task is archived too)
        if self.parent_id:
            group = [self.parent, *self.parent.subtasks.select_related("assignee")]
        else:
            group = list(self.subtasks.select_related("assignee"))
        if self.archived_at is None:
            group = [task for task in group if task.archived_at is None]
        others = active_people((task for task in group if task.pk != self.pk), leave_out=responsible)
        return responsible, others

    def can_contribute(self, user):
        """Who may comment on the task and add files: everyone who can see it, except an executive (release 1.2),
        who reads everything and changes nothing. Release 1.6: nobody on an archived task."""
        return not user.is_read_only and not self.is_archived

    def can_update_status(self, user):
        """Who may change the status: the same people, plus the person the task is assigned to (never on an
        archived task, release 1.6)."""
        if self.is_archived:
            return False
        return self.can_edit(user) or (self.assignee_id is not None and self.assignee_id == user.pk)

    def clean(self):
        if self.start_date and self.due_date and self.due_date < self.start_date:
            raise ValidationError({"due_date": _("The due date can't be before the start date.")})
        if self.parent:
            if self.parent_id == self.pk:
                raise ValidationError({"parent": _("A task can't be its own subtask.")})
            if self.parent.parent_id:
                raise ValidationError({"parent": _("A subtask can't have its own subtasks.")})
            if self.parent.project_id != self.project_id:
                raise ValidationError(
                    {"parent": _("A subtask must be in the same project as its main task.")}
                )
            if self.pk and self.subtasks.exists():
                raise ValidationError(
                    {"parent": _("This task has its own subtasks, so it can't become a subtask.")}
                )

    def save(self, *args, **kwargs):
        # Remember when the task was finished (we'll use this in reports)
        if self.status == self.Status.DONE:
            if self.completed_at is None:
                self.completed_at = timezone.now()
        else:
            self.completed_at = None
        super().save(*args, **kwargs)

        # The person an open task is given to is always in the project's team, so they can open it.
        # This adds them when an admin gives them the task, or when a finished task is opened again.
        self.joined_team = False
        if self.assignee_id and self.status != self.Status.DONE:
            self.joined_team = self.project.add_to_team(self.assignee, added_by=self.saved_by)

    @property
    def is_overdue(self):
        """Late (late_tasks()). Lists get it from with_lateness() in their own query. Otherwise: no due date, done or
        not due yet is never late, and an open task due before today is late, without reading anything; only a task
        awaiting approval past its due date asks the database (the history: when approval was asked)."""
        if "is_late" in self.__dict__:
            return self.is_late
        if self.archived_at is not None:  # (release 1.6: never late; its project's is checked by the query below)
            return False
        if self.due_date is None or self.status == self.Status.DONE or self.due_date >= timezone.localdate():
            return False
        if (self.status != self.Status.AWAITING and not self.project.is_archived) or self.pk is None:
            return True
        return Task.objects.filter(pk=self.pk).late().exists()

    @property
    def share(self):
        """Release 1.6: this task's share of its project's weight, in % (weight_share()); None for a task archived on
        its own, which counts in no progress. Lists get the project's total from with_share() in their own query;
        otherwise it is added up here."""
        if self.archived_at is not None:
            return None
        if "project_weight" in self.__dict__:
            total = self.project_weight
        else:
            total = Task.objects.filter(project_id=self.project_id, archived_at__isnull=True).aggregate(
                total=Coalesce(Sum("weight"), 0))["total"]
        return weight_share(self.weight, total)

    @property
    def waiting_for(self):
        """The tasks this one waits for that aren't done yet. Release 1.6: an archived task is waited for no longer."""
        return [task for task in self.depends_on.all() if task.status != self.Status.DONE and task.archived_at is None]

    def waits_for(self, other):
        """True if this task waits for `other`, directly or through a chain of other tasks."""
        seen = set()
        to_check = [self]
        while to_check:
            task = to_check.pop()
            for dependency in task.depends_on.all():
                if dependency.pk == other.pk:
                    return True
                if dependency.pk not in seen:
                    seen.add(dependency.pk)
                    to_check.append(dependency)
        return False

    @property
    def status_color(self):
        return self.STATUS_COLORS.get(self.status, "secondary")

    @property
    def priority_color(self):
        return PRIORITY_COLORS.get(self.priority, "secondary")


class TaskBlock(models.Model):
    """A time a task was Blocked (release 1.5): why, since when and by whom, when it should end, and when and by whom
    it ended (empty while the task is still blocked). Written only by projects/status.py change_status(): opened
    when a task becomes Blocked, closed when it leaves Blocked. Tasks that were blocked before release 1.5 have no
    record (nothing was converted)."""

    task = models.ForeignKey(Task, on_delete=models.CASCADE, related_name="blocks")
    reason = models.TextField()
    started_at = models.DateTimeField(default=timezone.now)
    started_by = models.ForeignKey(  # empty if that account is ever deleted (the app deactivates people instead)
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    expected_end = models.DateField(null=True, blank=True)
    ended_at = models.DateTimeField(null=True, blank=True)
    ended_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta:
        ordering = ["-started_at", "-id"]
        constraints = [  # a task is blocked once at a time
            models.UniqueConstraint(fields=["task"], condition=Q(ended_at__isnull=True), name="one_open_block_per_task")
        ]

    def __str__(self):
        return f"{self.task} · {self.started_at:%Y-%m-%d}"

    @property
    def expected_end_passed(self):
        """Still open, and its expected end is before today."""
        return self.ended_at is None and self.expected_end is not None and self.expected_end < timezone.localdate()


class Comment(models.Model):
    task = models.ForeignKey(Task, on_delete=models.CASCADE, related_name="comments")
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="comments"
    )
    body = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    # The comment written when someone blocks a task starts with this marker (release 1.1, see projects/blocking.py).
    # It is stored as is, the same in every language; the pages show "Reason for blocking" in the reader's
    # language instead of it.
    BLOCKING_MARKER = "[blocked] "
    # Release 1.6: the comment written when a manager sends a task back (projects/status.py), shown as
    # "Reason for sending back" in the reader's language
    SENT_BACK_MARKER = "[sent back] "

    class Meta:
        ordering = ["created_at"]

    def __str__(self):
        return _("Comment by %(person)s on %(task)s") % {"person": self.author, "task": self.task}

    @property
    def blocking_reason(self):
        """The reason, when this comment says why the task was blocked; None for an ordinary comment."""
        if self.body.startswith(self.BLOCKING_MARKER):
            return self.body[len(self.BLOCKING_MARKER):]
        return None

    @property
    def sent_back_reason(self):
        """The reason, when this comment says why the task was sent back (release 1.6); None otherwise."""
        if self.body.startswith(self.SENT_BACK_MARKER):
            return self.body[len(self.SENT_BACK_MARKER):]
        return None

    def can_delete(self, user):
        """The author can delete a comment, and so can anyone who can edit the task (release 1.6: never on an archived
        task)."""
        return not self.task.is_archived and (self.author_id == user.pk or self.task.can_edit(user))


class Attachment(models.Model):
    task = models.ForeignKey(Task, on_delete=models.CASCADE, related_name="attachments")
    file = models.FileField(upload_to="attachments/%Y/%m/")
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="attachments"
    )
    uploaded_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.file.name

    @property
    def filename(self):
        """The file's name without its folders, for example "quote.pdf"."""
        return os.path.basename(self.file.name)

    @property
    def size(self):
        """The file's size in bytes, or None if the file is missing from the disk."""
        try:
            return self.file.size
        except OSError:
            return None

    @cached_property
    def preview_type(self):
        """The type the browser may show this file as (a PDF or a picture, read from the file's first bytes:
        see projects/previews.py), or None when it can only be downloaded or is missing from the disk."""
        try:
            with self.file.storage.open(self.file.name, "rb") as file:
                return preview_type(file.read(HEAD_SIZE))
        except OSError:
            return None

    @property
    def is_picture(self):
        return bool(self.preview_type and self.preview_type.startswith("image/"))

    @property
    def is_pdf(self):
        return self.preview_type == PDF

    def can_delete(self, user):
        """The person who uploaded a file can delete it, and so can anyone who can edit the task (release 1.6: never
        on an archived task)."""
        return not self.task.is_archived and (self.uploaded_by_id == user.pk or self.task.can_edit(user))


@receiver(post_delete, sender=Attachment)
def delete_attachment_file(sender, instance, **kwargs):
    """When an attachment is deleted (on its own, or with its task), delete its file from the disk too.
    on_commit waits until the database change is final before touching the disk."""
    name, storage = instance.file.name, instance.file.storage
    if name:
        transaction.on_commit(lambda: storage.delete(name))


def get_feedback_model():
    from django.apps import apps

    return apps.get_model("accounts", "Feedback")


class TicketQuerySet(models.QuerySet):
    def visible_to(self, user):
        """Release 1.6 (tickets): a person sees the tickets they opened; admins and executives see them all."""
        if not user.is_authenticated:
            return self.none()
        if user.sees_everything:
            return self
        return self.filter(opened_by=user)


class Ticket(models.Model):
    """Release 1.6: a ticket someone opens for the IT team (projects/tickets.py). It is Open or Closed. Admins may make
    a task of it (in a project they choose); it closes by itself when that task is done, or when an admin or the
    person who opened it closes it, with a reason. The person who opened it only sees the ticket, never the task."""

    class Status(models.TextChoices):
        OPEN = "open", gettext_lazy("Open")
        CLOSED = "closed", gettext_lazy("Closed")

    STATUS_COLORS = {"open": "blue", "closed": "secondary"}

    title = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    file = models.FileField(upload_to="tickets/%Y/%m/", blank=True)  # the same rules as a task's files
    opened_by = models.ForeignKey(  # empty if that account is ever deleted (the app deactivates people instead)
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="tickets"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.OPEN, db_default=Status.OPEN)
    task = models.OneToOneField(  # the task made from it; empty if that task is ever deleted
        Task, null=True, blank=True, on_delete=models.SET_NULL, related_name="ticket"
    )
    converted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    converted_at = models.DateTimeField(null=True, blank=True)
    closed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    closed_at = models.DateTimeField(null=True, blank=True)
    # Why it was closed; empty when it closed by itself because its task was done
    close_reason = models.TextField(blank=True, default="", db_default="")

    objects = TicketQuerySet.as_manager()
    history = HistoricalRecords()

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return self.title

    def get_absolute_url(self):
        return reverse("ticket_detail", args=[self.pk])

    @property
    def is_open(self):
        return self.status == self.Status.OPEN

    @property
    def closed_by_its_task(self):
        """Closed by itself: its task was done (no reason was given)."""
        return self.status == self.Status.CLOSED and not self.close_reason and self.task_id is not None

    @property
    def status_color(self):
        return self.STATUS_COLORS.get(self.status, "secondary")

    @property
    def filename(self):
        return os.path.basename(self.file.name) if self.file else ""


class Notification(models.Model):
    """A short message for one person, shown under the bell in the top bar (Stage 19).
    Only the text's ingredients are saved (what happened, to which task, who did it): the words are
    written when the page is shown, in the language of the person who reads it."""

    class Kind(models.TextChoices):
        ASSIGNED = "assigned", gettext_lazy("A task was assigned to you")
        # About a project, not a task (Step 23)
        ADDED_TO_TEAM = "added_to_team", gettext_lazy("You were added to a project's team")
        MANAGER = "manager", gettext_lazy("You are now a project's manager")
        CO_MANAGER = "co_manager", gettext_lazy("You were given the manager role in a project")
        MANAGER_ENDED = "manager_ended", gettext_lazy("You are no longer a project's manager")
        CO_MANAGER_ENDED = "co_manager_ended", gettext_lazy("Your manager role in a project was taken away")
        # About a task again (Step 24): the last task it was waiting for is done
        UNBLOCKED = "unblocked", gettext_lazy("A task you were waiting for is done")
        # Release 1.6 (tickets): a new ticket (to the admins); a task was made from yours, or it was closed
        TICKET_NEW = "ticket_new", gettext_lazy("A new ticket was opened")
        TICKET_CONVERTED = "ticket_converted", gettext_lazy("A task was made from your ticket")
        TICKET_CLOSED = "ticket_closed", gettext_lazy("Your ticket was closed")
        # Release 1.6 (feedback): new feedback (to the admins); an admin replied to yours
        FEEDBACK_NEW = "feedback_new", gettext_lazy("New feedback was sent")
        FEEDBACK_REPLY = "feedback_reply", gettext_lazy("An admin replied to your feedback")
        # Release 1.6, about a task: approval was asked (to the managers), it was approved or sent back (to its person)
        APPROVAL_ASKED = "approval_asked", gettext_lazy("A task awaits your approval")
        APPROVED = "approved", gettext_lazy("Your task was approved")
        SENT_BACK = "sent_back", gettext_lazy("Your task was sent back")

    # What the notification is about: a task (ASSIGNED) or a project (the other kinds)
    PROJECT_KINDS = ("added_to_team", "manager", "co_manager", "manager_ended", "co_manager_ended")

    recipient = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notifications")
    kind = models.CharField(max_length=20, choices=Kind.choices)
    task = models.ForeignKey(Task, null=True, blank=True, on_delete=models.CASCADE, related_name="notifications")
    project = models.ForeignKey(
        Project, null=True, blank=True, on_delete=models.CASCADE, related_name="notifications"
    )
    # Release 1.6: about a ticket (the ticket kinds)
    ticket = models.ForeignKey(Ticket, null=True, blank=True, on_delete=models.CASCADE, related_name="notifications")
    # Release 1.6: about feedback (the feedback kinds)
    feedback = models.ForeignKey(
        "accounts.Feedback", null=True, blank=True, on_delete=models.CASCADE, related_name="notifications"
    )
    actor = models.ForeignKey(  # who did it; empty if that account no longer exists
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [models.Index(fields=["recipient", "read_at"])]
        constraints = [  # about a task, a project or (release 1.6) a ticket or feedback: exactly one of them
            models.CheckConstraint(
                condition=Q(task__isnull=False, project__isnull=True, ticket__isnull=True, feedback__isnull=True)
                | Q(task__isnull=True, project__isnull=False, ticket__isnull=True, feedback__isnull=True)
                | Q(task__isnull=True, project__isnull=True, ticket__isnull=False, feedback__isnull=True)
                | Q(task__isnull=True, project__isnull=True, ticket__isnull=True, feedback__isnull=False),
                name="notification_about_one_thing",
            )
        ]

    def __str__(self):
        return f"{self.get_kind_display()} → {self.recipient}"

    @property
    def ago(self):
        """Like "5 minutes ago" (the same words as the activity pages)."""
        if timezone.now() - self.created_at < timedelta(minutes=1):
            return _("just now")
        return _("%(time)s ago") % {"time": timesince(self.created_at)}

    @property
    def target(self):
        """What a click opens: the task, the project or (release 1.6) the ticket, or the address of the feedback
        page (Administration's list for a new remark, "My feedback" for a reply)."""
        if self.feedback_id:
            return reverse("admin_feedback") if self.kind == self.Kind.FEEDBACK_NEW else reverse("my_feedback")
        return self.task or self.project or self.ticket

    @property
    def project_of_target(self):
        """The project the notification is about (a task's project for a task notification); None for a ticket or
        feedback."""
        if self.ticket_id or self.feedback_id:
            return None
        return self.project or self.task.project

    @classmethod
    def for_person(cls, user):
        """What this person may see: their own notifications, about tasks or projects they can still see
        (someone taken out of a team no longer gets a link to a project they can't open)."""
        return cls.objects.filter(
            Q(task__in=Task.objects.visible_to(user)) | Q(project__in=Project.objects.visible_to(user))
            | Q(ticket__in=Ticket.objects.visible_to(user))
            | Q(feedback__in=get_feedback_model().visible_to(user)),
            recipient=user,
        )


class EmailOutbox(models.Model):
    """An email waiting to be sent, being sent, sent, or given up (Step 26). It is written first, then sent by
    projects/outbox.py. Once an email is sent, its text is erased: only who, what and when stay (a password
    reset link, for example, must not stay in the database)."""

    to = models.CharField(max_length=254)
    subject = models.CharField(max_length=255)
    text = models.TextField(blank=True)
    html = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    attempts = models.PositiveSmallIntegerField(default=0)  # how many times sending failed
    last_attempt_at = models.DateTimeField(null=True, blank=True)
    last_error = models.CharField(max_length=500, blank=True)
    claimed_at = models.DateTimeField(null=True, blank=True)  # set while someone is sending it
    sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [models.Index(fields=["sent_at", "attempts"])]

    def __str__(self):
        return f"{self.subject} → {self.to}"

    @property
    def state(self):
        """"sent", "failed" (given up after too many tries) or "waiting"."""
        if self.sent_at:
            return "sent"
        return "failed" if self.attempts >= settings.EMAIL_MAX_ATTEMPTS else "waiting"
