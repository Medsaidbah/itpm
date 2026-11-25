"""Manager approval before a task is done (release 1.6, see docs/ROADMAP.md), an option of each project
(Project.requires_approval, off by default).

In a project that asks for it, the task's person (or anyone who may change its status) asks for approval: the task
becomes "Awaiting approval". A manager, a co-manager or an admin (Project.can_approve) then approves it (it becomes
Done) or sends it back with a reason (it becomes In progress again; the reason is added to the task's comments).
An approver sets Done directly, even on their own task. Nobody else can set Done in such a project.

A task awaiting approval can only be approved or sent back, even after the option is switched off (switching it
converts nothing): it can't be blocked, put back to To do, or reopened in another way first.

The rules are written once, in approval_problem(): projects/status.py change_status() checks them on every path
that changes a status, and the forms (the app's and the admin panel's) check them too, to show the reason next to
the field instead of an error page. With the option off and no task awaiting, nothing behaves differently."""

from django.utils.translation import gettext as _

from .models import Task

SENT_BACK_FIELD = "sent_back_reason"  # the name of the reason in the "Send back" dialog of the task's page


def approval_problem(task, old_status, new_status, by, reason=None, project=None):
    """Why the approval rules refuse this change of status, in the language of the page, or None when they allow it.
    old_status: the status in the database (None for a new task). by: the person making the change.
    reason: why the task is sent back; None when the path has no place to say it (the board, the forms, the admin
    panel): sending back is then refused, with a message that says where to do it.
    project: the task's project, when the task doesn't have it yet (a new task in the admin panel's form)."""
    if new_status == old_status:
        return None
    if old_status is None and new_status == Task.Status.AWAITING:
        return _("A new task can't be awaiting approval.")
    project = project or (task.project if task.project_id else None)
    if project is None:
        return None  # a new task of a new project (the admin panel's form): checked again when it is saved
    if old_status == Task.Status.AWAITING:
        if not project.can_approve(by):
            return _("Only the project's managers and admins can approve this task or send it back.")
        if new_status == Task.Status.DONE:
            return None  # approved
        if new_status != Task.Status.IN_PROGRESS:
            return _("A task awaiting approval can only be approved (Done) or sent back (In progress).")
        if reason is None:
            return _("To send the task back, use “Send back” on the task's page: it asks why.")
        if not reason.strip():
            return missing_sent_back_reason_message()
        return None
    if new_status == Task.Status.AWAITING:
        if not project.requires_approval:
            return _("This project doesn't ask for approval before a task is done.")
        return None
    if new_status == Task.Status.DONE and project.requires_approval and not project.can_approve(by):
        return _("In this project, a manager approves a task before it is done: ask for approval instead.")
    return None


def missing_sent_back_reason_message():
    return _("Say why the task is sent back. The reason is added to the task's comments.")


def awaiting_since(task):
    """When approval was asked: the start of the task's latest stretch in "Awaiting approval", read from its history
    (saves while it waits, like a new due date, don't restart it). None when the history doesn't say."""
    since = None
    for version in task.history.order_by("-history_date", "-history_id").only("status", "history_date"):
        if version.status != Task.Status.AWAITING:
            break
        since = version.history_date
    return since
