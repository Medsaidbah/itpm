"""Archiving instead of deleting (release 1.6, see docs/ROADMAP.md). Every rule about archiving is here.

Who:
- a project is archived and restored by admins and its main manager (not the co-managers: the budget's rule);
- a task by any editor of its project (admins, the manager, the co-managers), while its project isn't archived.

What an archived project or task is: read-only, for everyone (Project.can_edit, Task.can_edit, can_update_status,
can_contribute and the comment and file rules say no; change_status refuses it). It is hidden from the lists of
work: the project list (it has an "Archived" filter), the board, the timeline, My tasks, the home cards, the
Dashboard, the progress figures, the delay and the indicators, the "Late" filters, the daily reminder and the open
and overdue figures. The people who see it today still open it (a link, the filter, the project page's "Archived
tasks", the Activity, their notifications), with a banner. Its status stays as it is (a blocked task stays
blocked, a task awaiting approval keeps waiting) and comes back with it.

Cascades: archiving a main task archives its subtasks with it, and restoring it restores the ones archived with it.
A task of an archived project isn't archived itself: it comes back with the project. A subtask whose main task is
archived, or a task of an archived project, can't be restored on its own. Tasks that wait for an archived task
stop waiting for it, silently (Task.waiting_for).

Deleting (the owner's rule): only admins, and only an archived item (a task of an archived project counts), after a
confirmation; archiving is the normal way to remove something. The owner's second points (2026-12-08): an item nothing
was added to yet (empty_tasks, empty_projects) is deleted without being archived, by the people who may archive it,
with no time limit. delete_project() and delete_task() below are the only code that deletes a project or a task, and a
guard (pre_delete, at the bottom) refuses deleting a project or task that is neither archived nor empty, whatever the
path (the admin panel's delete and bulk delete included).

Only archive_* and restore_* below write archived_at and archived_by. A guard (the signals at the bottom) refuses,
whatever the path, any other save of an archived project, task, comment, file or team line, and any change of
archived_at made elsewhere; projects/tests/test_status.py checks every address of the app against it."""

from django.db import transaction
from django.db.models import Exists, OuterRef, Q
from django.db.models.signals import m2m_changed, pre_delete, pre_save
from django.dispatch import receiver
from django.utils import timezone
from django.utils.translation import gettext as _

from .models import Attachment, Comment, Project, ProjectMember, Task, TaskBlock, Ticket


class ArchiveRefused(Exception):
    """The change was refused (nothing was saved). `message` says why, in the language of the page."""

    def __init__(self, message):
        super().__init__(message)
        self.message = message


class ArchivedItemWrite(Exception):
    """Something tried to change an archived item (the guard below): a bug, never a person's mistake."""


# ---------- Who ----------


def can_archive_project(project, user):
    return not project.is_archived and (user.is_admin or user.pk == project.manager_id)


def can_restore_project(project, user):
    return project.is_archived and (user.is_admin or user.pk == project.manager_id)


def can_archive_task(task, user):
    """Any editor of the project; a subtask of an archived main task is archived already."""
    return task.archived_at is None and task.project.can_edit(user)  # (can_edit: never in an archived project)


def can_restore_task(task, user):
    return task.archived_at is not None and restore_problem(task) is None and task.project.can_edit(user)


def restore_problem(task):
    """Why this task can't come back on its own, or None."""
    if task.project.is_archived:
        return _("This task's project is archived: restore the project first.")
    if task.parent_id and task.parent.archived_at is not None:
        return _("This subtask's main task is archived: restore the main task first.")
    return None


def can_delete_project(project, user):
    return delete_problem(project, user) is None


def can_delete_task(task, user):
    return delete_problem(task, user) is None


def delete_problem(item, user):
    """Why this person can't delete this project or task, or None.
    - Archived (a task of an archived project counts): only admins delete it.
    - Not archived (the owner's second points, 2026-12-08): only if nothing was added to it yet (is_empty), by the
      people who may archive it: a task, admins, the manager and the co-managers; a project, admins and the main
      manager. Anything else can only be archived."""
    if item.is_archived:
        return None if user.is_admin else _("Only admins can delete an archived item.")
    if isinstance(item, Project):
        if not can_archive_project(item, user):
            return _("Only admins and the project's manager can delete this project.")
        if not is_empty(item):
            return _("This project already has tasks or people in its team, so it can only be archived.")
        return None
    if not can_archive_task(item, user):
        return _("Only admins, the project's manager and its co-managers can delete this task.")
    if not is_empty(item):
        return _("Something was already added to this task (a comment, a file, a subtask, a link, a block or a "
                 "status change), so it can only be archived.")
    return None


# ---------- Empty: nothing was added yet (the owner's second points, 2026-12-08) ----------


def empty_tasks(tasks=None):
    """The tasks nothing was added to yet, which may be deleted instead of archived: no comment, file, subtask (archived
    ones count) or link to another task (either way), never blocked, not made from a ticket, and To do since they were
    made (no other status in their history). Editing a task's title, details, person, dates, priority or weight adds
    nothing. One database query, whatever the number of tasks."""
    tasks = Task.objects.all() if tasks is None else tasks
    task = OuterRef("pk")
    return tasks.filter(
        ~Exists(Comment.objects.filter(task=task)),
        ~Exists(Attachment.objects.filter(task=task)),
        ~Exists(Task.objects.filter(parent=task)),
        ~Exists(Task.depends_on.through.objects.filter(Q(from_task=task) | Q(to_task=task))),
        ~Exists(TaskBlock.objects.filter(task=task)),
        ~Exists(Ticket.objects.filter(task=task)),
        ~Exists(Task.history.model.objects.filter(id=task).exclude(status=Task.Status.TODO)),
        status=Task.Status.TODO,
    )


def empty_projects(projects=None):
    """The projects nothing was added to yet, which may be deleted instead of archived: no task (archived ones count)
    and nobody in the team besides the manager. Editing a project's details, dates, status, type or budget adds
    nothing. One database query, whatever the number of projects."""
    projects = Project.objects.all() if projects is None else projects
    return projects.filter(
        ~Exists(Task.objects.filter(project=OuterRef("pk"))),
        ~Exists(ProjectMember.objects.filter(project=OuterRef("pk")).exclude(user=OuterRef("manager"))),
    )


def is_empty(item):
    """Nothing was added to this project or task yet (empty_projects, empty_tasks), read from the database."""
    found = empty_projects() if isinstance(item, Project) else empty_tasks()
    return found.filter(pk=item.pk).exists()


# ---------- Deleting ----------


def _lock(model, pk):
    """Locks this row until the end of the transaction: a new row that points to it (a comment, a task, a team line)
    waits, then fails if the row was deleted."""
    list(model.objects.select_for_update().filter(pk=pk).order_by().values_list("pk", flat=True))


def delete_project(project, by):
    """Its tasks, comments, files and team go with it. The history keeps a trace ("deleted the project"). The rule is
    checked with the project's row locked, so nothing can be added to an empty project while it is deleted."""
    with transaction.atomic():
        _lock(Project, project.pk)
        problem = delete_problem(project, by)
        if problem:
            raise ArchiveRefused(problem)
        project.delete()


def delete_task(task, by):
    """Its subtasks, comments and files go with it (an empty task has none). Checked with the task's row locked, like
    delete_project."""
    with transaction.atomic():
        _lock(Task, task.pk)
        problem = delete_problem(task, by)
        if problem:
            raise ArchiveRefused(problem)
        task.delete()


# ---------- Archiving and restoring ----------


def _write(item, archived_at, by):
    """The only place archived_at and archived_by are written: a normal save, recorded in the history (the
    Activity shows it), let through by the guard."""
    item.archived_at = archived_at
    item.archived_by = by if archived_at else None
    item._history_user = by
    item._archive_change = True
    try:
        item.save()
    finally:
        item._archive_change = False


def archive_project(project, by):
    if not can_archive_project(project, by):
        raise ArchiveRefused(_("Only admins and the project's manager can archive this project."))
    _write(project, timezone.now(), by)


def restore_project(project, by):
    if not can_restore_project(project, by):
        raise ArchiveRefused(_("Only admins and the project's manager can restore this project."))
    _write(project, None, by)


def archive_task(task, by):
    """The task, and its subtasks that aren't archived yet (at the same moment, so they come back with it)."""
    if not can_archive_task(task, by):
        raise ArchiveRefused(_("Only the project's manager and admins can archive this task."))
    now = timezone.now()
    with transaction.atomic():
        for subtask in task.subtasks.filter(archived_at__isnull=True):
            _write(subtask, now, by)
        _write(task, now, by)


def restore_task(task, by):
    """The task, and its subtasks archived with it (subtasks archived on their own before stay archived)."""
    problem = restore_problem(task) if task.archived_at is not None else None
    if problem:
        raise ArchiveRefused(problem)
    if not can_restore_task(task, by):
        raise ArchiveRefused(_("Only the project's manager and admins can restore this task."))
    with transaction.atomic():
        archived_at = task.archived_at
        _write(task, None, by)
        for subtask in task.subtasks.filter(archived_at=archived_at):
            _write(subtask, None, by)


def keep_archive_state(item):
    """For the admin panel's Revert: an old version never archives or restores anything (the item keeps its
    archive state of now)."""
    if item.pk is None:
        return
    item.archived_at, item.archived_by_id = (
        type(item).objects.filter(pk=item.pk).values_list("archived_at", "archived_by_id").get())


# ---------- The guard: nothing else writes to an archived item ----------


def _task_archived_in_database(task_id):
    row = Task.objects.filter(pk=task_id).values_list("archived_at", "project__archived_at").first()
    return bool(row and (row[0] or row[1]))


def _project_archived_in_database(project_id):
    return Project.objects.filter(pk=project_id, archived_at__isnull=False).exists()


@receiver(pre_save, sender=Project, dispatch_uid="archive-guard-project")
def guard_project(sender, instance, raw=False, **kwargs):
    if raw or getattr(instance, "_archive_change", False) or instance.pk is None:
        if instance.pk is None and instance.archived_at is not None and not getattr(instance, "_archive_change", False):
            raise ArchivedItemWrite("A new project can't be archived.")
        return
    archived_at = Project.objects.filter(pk=instance.pk).values_list("archived_at", flat=True).first()
    if archived_at is not None:
        raise ArchivedItemWrite(f"Project {instance.pk} is archived: it can't be changed.")
    if instance.archived_at is not None:
        raise ArchivedItemWrite("Archive a project with projects.archive.archive_project().")


@receiver(pre_save, sender=Task, dispatch_uid="archive-guard-task")
def guard_task(sender, instance, raw=False, **kwargs):
    if raw or getattr(instance, "_archive_change", False):
        return
    if instance.pk is None:
        if instance.archived_at is not None:
            raise ArchivedItemWrite("A new task can't be archived.")
        if _project_archived_in_database(instance.project_id) or (
                instance.parent_id and _task_archived_in_database(instance.parent_id)):
            raise ArchivedItemWrite("A task can't be added to an archived project or main task.")
        return
    row = Task.objects.filter(pk=instance.pk).values_list("archived_at", "project__archived_at").first()
    if row and (row[0] or row[1]):
        raise ArchivedItemWrite(f"Task {instance.pk} is archived: it can't be changed.")
    if instance.archived_at is not None:
        raise ArchivedItemWrite("Archive a task with projects.archive.archive_task().")


@receiver(pre_save, sender=Comment, dispatch_uid="archive-guard-comment")
@receiver(pre_save, sender=Attachment, dispatch_uid="archive-guard-attachment")
def guard_task_content(sender, instance, raw=False, **kwargs):
    if not raw and _task_archived_in_database(instance.task_id):
        raise ArchivedItemWrite("Nothing can be added to an archived task.")


@receiver(pre_save, sender=ProjectMember, dispatch_uid="archive-guard-member")
def guard_team(sender, instance, raw=False, **kwargs):
    if not raw and _project_archived_in_database(instance.project_id):
        raise ArchivedItemWrite("The team of an archived project can't change.")


@receiver(m2m_changed, sender=Task.depends_on.through, dispatch_uid="archive-guard-links")
def guard_links(sender, instance, action, reverse, pk_set, **kwargs):
    """The tasks an archived task waits for stay as they are, and no task starts waiting for an archived one (an
    active task's old link to an archived task may still be removed)."""
    if action not in ("pre_add", "pre_remove", "pre_clear"):
        return
    others = list(pk_set or [])
    waiting, waited_for = ([instance.pk], others) if not reverse else (others, [instance.pk])
    if any(_task_archived_in_database(pk) for pk in waiting):
        raise ArchivedItemWrite("The links of an archived task can't change.")
    if action == "pre_add" and any(_task_archived_in_database(pk) for pk in waited_for):
        raise ArchivedItemWrite("A task can't start waiting for an archived task.")


@receiver(pre_delete, sender=Project, dispatch_uid="delete-guard-project")
def guard_project_delete(sender, instance, **kwargs):
    """Only an archived project, or one nothing was added to yet (empty_projects), is ever deleted."""
    if not _project_archived_in_database(instance.pk) and not empty_projects().filter(pk=instance.pk).exists():
        raise ArchivedItemWrite(f"Project {instance.pk} is neither archived nor empty: it can't be deleted.")


@receiver(pre_delete, sender=Task, dispatch_uid="delete-guard-task")
def guard_task_delete(sender, instance, **kwargs):
    """Only an archived task (also the tasks deleted with their archived project or main task: they are archived with
    them), or one nothing was added to yet (empty_tasks), is ever deleted."""
    if not _task_archived_in_database(instance.pk) and not empty_tasks().filter(pk=instance.pk).exists():
        raise ArchivedItemWrite(f"Task {instance.pk} is neither archived nor empty: it can't be deleted.")
