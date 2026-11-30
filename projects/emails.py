"""Emails: the daily reminder, and the email someone gets when a task is assigned to them.

While developing, settings.py prints the emails in the terminal instead of sending them
(the "console" email backend). On the server, the real mail server goes in .env (Step 15).
Each email has two versions, made from two templates in templates/emails/:
a plain-text one (.txt) and a nicer HTML one (.html). Email programs show the one they can.

Each email is written in the language saved in the profile of the person who gets it (Stage 17c),
whatever the language of the person who caused it. Someone who hasn't chosen a language yet gets the
language in settings.EMAIL_DEFAULT_LANGUAGE (French unless changed).
"""

import logging
from dataclasses import dataclass
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.db.models import F, Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.template.loader import render_to_string
from django.utils import timezone, translation
from django.utils.formats import date_format
from django.utils.translation import gettext as _
from django.utils.translation import ngettext, pgettext

from . import outbox
from .models import Notification, Project, ProjectMember, Task

# Problems (like a mail server that is down) are written in the server's log
logger = logging.getLogger(__name__)

DUE_SOON_DAYS = 3  # "due soon" = due today, tomorrow or the day after
MAX_PER_SECTION = 20  # longer lists end with "...and 5 more"


# ---------- Sending ----------


def email_language(person):
    """The language of the emails this person gets: the one in their profile; when they haven't chosen one
    yet (or it is unknown), settings.EMAIL_DEFAULT_LANGUAGE."""
    if person.language in dict(settings.LANGUAGES):
        return person.language
    if settings.EMAIL_DEFAULT_LANGUAGE in dict(settings.LANGUAGES):
        return settings.EMAIL_DEFAULT_LANGUAGE
    return person.get_language()


def render_email(template, context, language=None, site_url=None):
    """The plain-text and HTML versions of an email: emails/<template>.txt and .html,
    written in the given language (the language of the person who gets the email).
    site_url: the address the links start with (SITE_URL from settings.py unless told otherwise)."""
    context = {**context, "site_url": site_url or settings.SITE_URL}
    with translation.override(language or translation.get_language()):
        text = render_to_string(f"emails/{template}.txt", context)
        html = render_to_string(f"emails/{template}.html", context)
    return text, html


def send_email(to, subject, template, context, language=None, wait=False):
    """Writes one email in the outbox and sends it (projects/outbox.py): in a background thread in the app, so
    nobody waits for the mail server and a failed email is tried again later. wait=True (or tests): it is sent
    at once, and if the mail server says no, this raises an error."""
    subject = " ".join(str(subject).split())  # an email subject must be on one line
    text, html = render_email(template, {**context, "subject": subject}, language)
    row = outbox.queue(to, subject[:255], text, html)
    if wait:
        outbox.deliver(row.pk, raise_errors=True)
    else:
        outbox.send_now_or_later(row.pk)


# ---------- The daily reminder ----------


@dataclass
class Section:
    """One list in the reminder, like "Overdue (2)"."""

    title: str
    tasks: list  # the tasks shown (at most MAX_PER_SECTION)
    count: int  # how many there are in total
    late: bool = False  # shown in red
    show_assignee: bool = False  # for project managers: who the task is assigned to

    @property
    def more(self):
        return self.count - len(self.tasks)


def describe_due_date(task, today):
    """Like "4 days late", "due today", "due tomorrow" or "due Sun 11 Oct"."""
    days = (task.due_date - today).days
    if days < 0:
        return ngettext("%(count)d day late", "%(count)d days late", -days) % {"count": -days}
    if days == 0:
        return _("due today")
    if days == 1:
        return _("due tomorrow")
    return _("due %(date)s") % {"date": date_format(task.due_date, _("D j M"))}


def reminder_for(person, today):
    """Everything the daily reminder tells this person, ready for the email templates.
    "sections" is empty when there is nothing to remind them of.
    The texts are written in the language of the person."""
    with translation.override(email_language(person)):
        return _reminder_for(person, today)


def waiting_for_approval_of(person):
    """Release 1.6: the tasks awaiting approval that this person may approve (Project.can_approve: every project for
    an admin, the projects they manage or co-manage for the others), in open projects, never archived ones."""
    waiting = (
        Task.objects.visible_to(person).not_archived()
        .filter(status=Task.Status.AWAITING, project__status__in=Project.ACTIVE_STATUSES)
        .select_related("project", "assignee")
        .order_by(F("due_date").asc(nulls_last=True), "id")
    )
    if person.is_admin:
        return waiting
    return waiting.filter(
        Q(project__manager=person)
        | Q(project__in=ProjectMember.objects.filter(user=person, is_manager=True).values("project"))
    )


def _reminder_for(person, today):
    open_tasks = (
        Task.objects.visible_to(person).not_archived()  # never a task the person can't open, nor an archived one
        .filter(project__status__in=Project.ACTIVE_STATUSES, due_date__isnull=False)
        .exclude(status=Task.Status.DONE)
        .select_related("project", "assignee")
        .order_by("due_date", "id")
    )
    # Release 1.6: not the person's tasks awaiting approval (they can do nothing about them now)
    mine = open_tasks.filter(assignee=person).exclude(status=Task.Status.AWAITING)
    overdue = list(mine.late(today))  # the one late rule (models.late_tasks)
    due_soon = list(mine.filter(due_date__gte=today, due_date__lt=today + timedelta(days=DUE_SOON_DAYS)))
    # For project managers: late tasks in their projects that are someone else's (or nobody's)
    late_in_my_projects = list(
        open_tasks.filter(
            Q(project__manager=person)
            | Q(project__in=ProjectMember.objects.filter(user=person, is_manager=True).values("project")),
        ).late(today).exclude(assignee=person)
    )
    # Release 1.6: for the people who approve (projects/approval.py: admins, managers, co-managers), the tasks waiting
    # for their approval, due date or not; never an archived one
    waiting_for_me = list(waiting_for_approval_of(person))

    sections = []
    summary = []  # for the subject, like "2 overdue, 1 due soon"
    for title, tasks, late, show_assignee, short in [
        (_("Overdue"), overdue, True, False, _("%(count)d overdue")),
        (
            ngettext("Due in the next %(days)d day", "Due in the next %(days)d days", DUE_SOON_DAYS)
            % {"days": DUE_SOON_DAYS},
            due_soon, False, False, _("%(count)d due soon"),
        ),
        (_("Late in projects you manage"), late_in_my_projects, True, True, _("%(count)d late in your projects")),
        (_("Waiting for your approval"), waiting_for_me, False, True, _("%(count)d waiting for your approval")),
    ]:
        if not tasks:
            continue
        for task in tasks:
            task.due_text = describe_due_date(task, today) if task.due_date else _("No due date")
        sections.append(Section(title, tasks[:MAX_PER_SECTION], len(tasks), late, show_assignee))
        summary.append(short % {"count": len(tasks)})

    separator = pgettext("separator between items of a list", ", ")
    return {
        "person": person,
        "today": today,
        "manages_projects": person.managed_projects.exists(),  # for the last line of the email
        "approves": bool(waiting_for_me),
        "sections": sections,
        "subject": (
            _("Your tasks: %(summary)s") % {"summary": separator.join(summary)}
            if summary
            else _("Your tasks: nothing urgent")
        ),
    }


@login_required
def reminder_preview(request):
    """Shows your reminder email as it would look today, to check its design.
    ?text=1 shows the plain-text version. Admins can add ?user=<number> to see someone else's."""
    person = request.user
    if request.user.is_admin and request.GET.get("user", "").isdigit():
        person = get_object_or_404(get_user_model(), pk=request.GET["user"])
    reminder = reminder_for(person, timezone.localdate())
    # Shown the way the person will get it: in their language. The links start with the address this page was
    # opened at, not with SITE_URL: "127.0.0.1" and "localhost" are two different sites for a browser (each
    # keeps its own login), so a link to the other one would show the login page. The real emails use SITE_URL.
    here = f"{request.scheme}://{request.get_host()}"
    text, html = render_email("reminder", reminder, email_language(person), site_url=here)
    if request.GET.get("text"):
        return HttpResponse(text, content_type="text/plain; charset=utf-8")
    return HttpResponse(html)


# ---------- "You have a new task" ----------


def email_new_assignee(task, assigned_by):
    """Tells someone by email that a task was just given to them.
    Returns False if the email couldn't be sent (the task is saved anyway)."""
    person = task.assignee
    if not person.email or not person.email_assigned:
        return True  # no address, or the person doesn't want this email: nothing went wrong
    language = email_language(person)
    try:
        with translation.override(language):
            subject = _("New task for you: %(title)s") % {"title": task.title}
        send_email(
            person.email,
            subject,
            "assigned",
            {"task": task, "person": person, "assigned_by": assigned_by},
            language,
        )
    except Exception:  # like a mail server that is down or refuses the email
        logger.exception("Couldn't send the new task email to %s", person.email)
        return False
    return True


# ---------- Changes in a project's team or roles (Step 23) ----------


def project_event_texts(kind, project, actor):
    """The subject, the sentence and the explanation of a project email, in the current language.
    Call it inside translation.override(...)."""
    names = {"actor": actor or _("An administrator"), "project": project.name}
    if kind == Notification.Kind.ADDED_TO_TEAM:
        return (
            _("You were added to the project: %(project)s") % names,
            _("%(actor)s added you to the team of the project “%(project)s”.") % names,
            _("You can now see this project and its tasks."),
        )
    if kind == Notification.Kind.MANAGER:
        return (
            _("You are now the manager of: %(project)s") % names,
            _("%(actor)s made you the manager of the project “%(project)s”.") % names,
            _("You can edit the project, its tasks and its team."),
        )
    if kind == Notification.Kind.CO_MANAGER:
        return (
            _("You were given the manager role in: %(project)s") % names,
            _("%(actor)s gave you the manager role in the project “%(project)s”.") % names,
            _("You can edit the project, its tasks and its team, like its manager."),
        )
    if kind == Notification.Kind.MANAGER_ENDED:
        return (
            _("You are no longer the manager of: %(project)s") % names,
            _("%(actor)s chose another manager for the project “%(project)s”.") % names,
            _("You stay in the team, as a member."),
        )
    return (  # CO_MANAGER_ENDED
        _("Your manager role was taken away in: %(project)s") % names,
        _("%(actor)s took away your manager role in the project “%(project)s”.") % names,
        _("You stay in the team, as a member."),
    )


def email_project_event(kind, project, person, actor):
    """Tells someone by email that their place in a project changed.
    Returns False if the email couldn't be sent (the change is saved anyway)."""
    if not person.email or not person.email_project:
        return True  # nobody to write to, or the person doesn't want this email: nothing went wrong
    language = email_language(person)
    try:
        with translation.override(language):
            subject, headline, detail = project_event_texts(kind, project, actor)
        send_email(
            person.email,
            subject,
            "project_event",
            {"project": project, "person": person, "headline": headline, "detail": detail},
            language,
        )
    except Exception:  # like a mail server that is down or refuses the email
        logger.exception("Couldn't send the project email (%s) to %s", kind, person.email)
        return False
    return True


# ---------- Passwords (Step 24) ----------


def email_password_reset(person, link):
    """The "forgot my password" email, with the one-time link. Raises an error if it can't be sent."""
    language = email_language(person)
    with translation.override(language):
        subject = _("Reset your password")
    send_email(person.email, subject, "password_reset", {"person": person, "link": link}, language)


def email_password_changed(person):
    """Tells someone that their password was just changed, so that they notice if it wasn't them.
    Returns False if the email couldn't be sent (the new password is saved anyway)."""
    if not person.email:
        return True
    language = email_language(person)
    try:
        with translation.override(language):
            subject = _("Your password was changed")
        send_email(person.email, subject, "password_changed", {"person": person}, language)
    except Exception:  # like a mail server that is down or refuses the email
        logger.exception("Couldn't send the password changed email to %s", person.email)
        return False
    return True


# ---------- A task you were waiting for is done (Step 24) ----------


def email_unblocked(task, finished, finished_by):
    """Tells the person assigned to `task` that `finished` (the last task it waited for) is done, so they
    can start. Returns False if the email couldn't be sent (the bell entry is saved anyway)."""
    person = task.assignee
    if not person.email or not person.email_unblocked:
        return True
    language = email_language(person)
    try:
        with translation.override(language):
            subject = _("You can start: %(title)s") % {"title": task.title}
        send_email(
            person.email,
            subject,
            "unblocked",
            {"task": task, "finished": finished, "finished_by": finished_by, "person": person},
            language,
        )
    except Exception:  # like a mail server that is down or refuses the email
        logger.exception("Couldn't send the unblocked task email to %s", person.email)
        return False
    return True


# ---------- Manager approval (release 1.6) ----------


def approval_texts(kind, task, actor):
    """The subject, the sentence and the explanation of an approval email, in the current language.
    Call it inside translation.override(...)."""
    names = {"actor": actor or _("A deleted user"), "title": task.title, "project": task.project.name}
    if kind == Notification.Kind.APPROVAL_ASKED:
        return (
            _("Approval asked: %(title)s") % names,
            _("%(actor)s finished the task “%(title)s” in the project “%(project)s” and asks for your approval.") % names,
            _("Open the task to approve it or send it back."),
        )
    if kind == Notification.Kind.APPROVED:
        return (
            _("Task approved: %(title)s") % names,
            _("%(actor)s approved your task “%(title)s” in the project “%(project)s”.") % names,
            _("The task is done."),
        )
    return (  # SENT_BACK
        _("Task sent back: %(title)s") % names,
        _("%(actor)s sent your task “%(title)s” back in the project “%(project)s”.") % names,
        _("The task is in progress again."),
    )


def email_approval(kind, task, person, actor, reason=""):
    """Tells someone by email that a task awaits their approval, or that their task was approved or sent back (with
    the reason). Under the person's "A task is given to me, or an approval concerns me" choice. Returns False if the email couldn't be sent (the
    change and the bell entry are saved anyway)."""
    if not person.email or not person.email_assigned:
        return True  # nobody to write to, or the person doesn't want these emails: nothing went wrong
    language = email_language(person)
    try:
        with translation.override(language):
            subject, headline, detail = approval_texts(kind, task, actor)
        send_email(
            person.email,
            subject,
            "approval",
            {"task": task, "person": person, "headline": headline, "detail": detail, "reason": reason},
            language,
        )
    except Exception:  # like a mail server that is down or refuses the email
        logger.exception("Couldn't send the approval email (%s) to %s", kind, person.email)
        return False
    return True


# ---------- Tickets (release 1.6) ----------


def ticket_event_texts(kind, ticket, actor):
    """The subject, the sentence and the explanation of a ticket email, in the current language.
    Call it inside translation.override(...)."""
    names = {"actor": actor or _("A deleted user"), "title": ticket.title,
             "person": ticket.opened_by or _("A deleted user")}
    if kind == Notification.Kind.TICKET_NEW:
        return (
            _("New ticket: %(title)s") % names,
            _("%(person)s opened the ticket “%(title)s”.") % names,
            _("Open it to make it a task, or close it."),
        )
    if kind == Notification.Kind.TICKET_CONVERTED:
        return (
            _("Ticket taken in hand: %(title)s") % names,
            _("%(actor)s made a task from your ticket “%(title)s”.") % names,
            _("The IT team is working on it. You will be told when it is closed."),
        )
    if ticket.closed_by_its_task:  # TICKET_CLOSED, by itself
        return (
            _("Ticket closed: %(title)s") % names,
            _("Your ticket “%(title)s” is closed: the work is done.") % names,
            "",
        )
    return (  # TICKET_CLOSED, by someone
        _("Ticket closed: %(title)s") % names,
        _("%(actor)s closed your ticket “%(title)s”.") % names,
        "",
    )


def email_ticket_event(kind, ticket, person, actor, reason=""):
    """Tells someone by email about a ticket (new, a task made from it, closed with the reason). These emails have no
    choice of their own. Returns False if the email couldn't be sent (the change and the bell entry are saved)."""
    if not person.email:
        return True
    language = email_language(person)
    try:
        with translation.override(language):
            subject, headline, detail = ticket_event_texts(kind, ticket, actor)
        send_email(
            person.email,
            subject,
            "ticket_event",
            {"ticket": ticket, "person": person, "headline": headline, "detail": detail, "reason": reason},
            language,
        )
    except Exception:  # like a mail server that is down or refuses the email
        logger.exception("Couldn't send the ticket email (%s) to %s", kind, person.email)
        return False
    return True


# ---------- Feedback (release 1.6) ----------


def email_feedback_reply(note):
    """Tells the author of a remark that an admin replied (with the reply). Always sent: they asked. Returns False if
    the email couldn't be sent (the reply and the bell entry are saved anyway)."""
    person = note.author
    if person is None or not person.email:
        return True
    language = email_language(person)
    try:
        with translation.override(language):
            subject = _("A reply to your feedback")
        send_email(person.email, subject, "feedback_reply", {"note": note, "person": person}, language)
    except Exception:  # like a mail server that is down or refuses the email
        logger.exception("Couldn't send the feedback reply email to %s", person.email)
        return False
    return True
