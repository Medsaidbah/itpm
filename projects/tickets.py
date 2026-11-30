"""Tickets (release 1.6, see docs/ROADMAP.md): something a person asks the IT team to do. Every rule about them is
here.

- Every active account except executives opens tickets (a title, details, one optional file with the same rules as a
  task's files), at most OPEN_TICKETS_LIMIT open at a time.
- A ticket is Open or Closed. Admins may make a task of it, in the project they choose, by the normal task path (so
  every task rule applies). It closes by itself when that task is done; an admin, or the person who opened it, may
  also close it, with a reason.
- The person who opened a ticket sees only their own tickets: the status, whether the IT team took it in hand, and why
  it was closed. Never the task, unless they are in its project's team anyway. Admins and executives see every ticket
  in the queue; executives only read.
- The admins are told of every new ticket (the bell and an email); the person who opened it, when a task is made from
  it and when someone else closes it. These emails have no choice of their own: they always go.
"""

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.files.base import ContentFile
from django.db import transaction
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from .emails import email_ticket_event
from .forms import MAX_UPLOAD_MB, CloseTicketForm, ConvertTicketForm, TaskForm, TicketForm
from .models import Attachment, Notification, Task, Ticket

OPEN_TICKETS_LIMIT = 10  # open tickets per person at a time


# ---------- Who ----------


def can_open(user):
    """Every active account except an executive (who changes nothing)."""
    return user.is_authenticated and user.is_active and not user.is_read_only


def can_manage(user):
    """Make a task of a ticket, close any ticket: admins only, in one queue."""
    return user.is_admin


def can_read_queue(user):
    """The queue of every ticket: admins, and executives (read-only)."""
    return user.sees_everything


def can_close(ticket, user):
    """An open ticket: admins, and the person who opened it."""
    return ticket.is_open and not user.is_read_only and (can_manage(user) or ticket.opened_by_id == user.pk)


def open_tickets_of(user):
    return Ticket.objects.filter(opened_by=user, status=Ticket.Status.OPEN).count()


def visible_tickets(request):
    return Ticket.objects.visible_to(request.user)


# ---------- Telling people ----------


def tell(request, kind, ticket, people, reason=""):
    """The bell and an email, for each of these people: not the person who did it, never a deactivated account.
    A mail server that is down only shows a warning: the ticket is saved anyway."""
    for person in people:
        if person is None or not person.is_active or person.pk == request.user.pk:
            continue
        Notification.objects.create(recipient=person, kind=kind, ticket=ticket, actor=request.user)
        if not email_ticket_event(kind, ticket, person, request.user, reason):
            messages.warning(
                request, _("The change is saved, but the email to %(person)s couldn't be sent.") % {"person": person}
            )


def admins():
    User = get_user_model()
    return User.objects.filter(role=User.Role.ADMIN, is_active=True).order_by("pk")


# ---------- Closing ----------


def close(ticket, by, reason=""):
    """Closes the ticket (an empty reason: closed by itself, its task is done)."""
    ticket.status = Ticket.Status.CLOSED
    ticket.closed_by, ticket.closed_at, ticket.close_reason = by, timezone.now(), reason
    ticket._history_user = by
    ticket.save()


def close_ticket_of_task(request, task):
    """Called by projects/status.py when a task becomes Done: the open ticket it was made from closes by itself, and the
    person who opened it is told."""
    ticket = Ticket.objects.filter(task=task, status=Ticket.Status.OPEN).select_related("opened_by").first()
    if ticket is not None:
        close(ticket, request.user)
        tell(request, Notification.Kind.TICKET_CLOSED, ticket, [ticket.opened_by])


# ---------- Pages ----------


@login_required
def ticket_list(request):
    """The tickets the person opened, the newest first."""
    context = {
        "tickets": Ticket.objects.filter(opened_by=request.user).select_related("task"),
        "can_open": can_open(request.user),
        "open_count": open_tickets_of(request.user),
        "limit": OPEN_TICKETS_LIMIT,
        "can_read_queue": can_read_queue(request.user),
    }
    return render(request, "projects/ticket_list.html", context)


@login_required
def ticket_new(request):
    if not can_open(request.user):
        raise PermissionDenied(_("Your role can only read: nothing was changed."))
    at_limit = open_tickets_of(request.user) >= OPEN_TICKETS_LIMIT
    if request.method == "POST" and not at_limit:
        form = TicketForm(request.POST, request.FILES)
        if form.is_valid():
            ticket = form.save(commit=False)
            ticket.opened_by = request.user
            ticket._history_user = request.user
            ticket.save()
            messages.success(request, _('Ticket "%(title)s" opened. The IT team will look at it.')
                             % {"title": ticket.title})
            tell(request, Notification.Kind.TICKET_NEW, ticket, admins())
            return redirect(ticket)
    else:
        form = TicketForm()
    if at_limit:
        messages.error(request, _("You already have %(limit)s open tickets. Open a new one once one of them is "
                                  "closed.") % {"limit": OPEN_TICKETS_LIMIT})
    context = {"form": form, "at_limit": at_limit, "max_upload_mb": MAX_UPLOAD_MB}
    return render(request, "projects/ticket_form.html", context)


@login_required
def ticket_detail(request, pk):
    """One ticket: for the person who opened it, and for admins and executives."""
    ticket = get_object_or_404(
        visible_tickets(request).select_related("opened_by", "converted_by", "closed_by", "task"), pk=pk)
    converts = can_manage(request.user) and ticket.is_open and ticket.task_id is None
    context = {
        "ticket": ticket,
        "mine": ticket.opened_by_id == request.user.pk,
        "can_read_queue": can_read_queue(request.user),
        "convert_form": ConvertTicketForm(initial={"title": ticket.title}) if converts else None,
        "close_form": CloseTicketForm() if can_close(ticket, request.user) else None,
        # The task made from it: admins and executives see it (the person who opened it, only the ticket)
        "task": ticket.task if can_read_queue(request.user) else None,
    }
    return render(request, "projects/ticket_detail.html", context)


@login_required
def ticket_file(request, pk):
    """A ticket's file, as a download, for the same people as the ticket."""
    ticket = get_object_or_404(visible_tickets(request), pk=pk)
    if not ticket.file:
        raise Http404(_("This ticket has no file."))
    try:
        file = ticket.file.open("rb")
    except OSError:
        raise Http404(_("This file is missing from the server."))
    return FileResponse(file, as_attachment=True, filename=ticket.filename)


QUEUE_FILTERS = {
    "open": lambda tickets: tickets.filter(status=Ticket.Status.OPEN, task__isnull=True),
    "in_hand": lambda tickets: tickets.filter(status=Ticket.Status.OPEN, task__isnull=False),
    "closed": lambda tickets: tickets.filter(status=Ticket.Status.CLOSED),
    "all": lambda tickets: tickets,
}


def queue_controls(request):
    """The queue's filters, sorts and groups (projects/listing.py): its state (the open ones to handle by default),
    who opened it, words of the title; the oldest first."""
    from .listing import Filter, Group, ListControls, Sort

    base = Ticket.objects.select_related("opened_by", "task")
    openers = get_user_model().objects.filter(pk__in=base.values("opened_by")).order_by("first_name", "last_name",
                                                                                        "username")
    filters = [
        Filter("state", _("State"), lambda: [("open", _("Open, to handle")), ("in_hand", _("Open, a task was made")),
                                             ("closed", Ticket.Status.CLOSED.label), ("all", _("All tickets"))],
               lambda tickets, value: QUEUE_FILTERS[value](tickets), default="open"),
        Filter("opened_by", _("Opened by"), lambda: [(person.pk, str(person)) for person in openers],
               lambda tickets, value: tickets.filter(opened_by_id=value)),
    ]
    sorts = [Sort("title", _("Ticket"), ("title",)), Sort("created", _("Opened on"), ("created_at",)),
             Sort("opened_by", _("Opened by"), ("opened_by__first_name", "opened_by__last_name"))]
    groups = [Group("status", _("Status"), ("status",), lambda ticket: ticket.get_status_display()),
              Group("opened_by", _("Opened by"), ("opened_by__first_name", "opened_by__last_name", "opened_by_id"),
                    lambda ticket: str(ticket.opened_by) if ticket.opened_by else _("A deleted user"))]
    return ListControls(request, base, filters=filters, search=("title",), sorts=sorts, default_sort="created",
                        groups=groups)


@login_required
def ticket_queue(request):
    """Every ticket, for the admins who handle them and the executives who read them. The open ones nobody took in
    hand yet by default, the oldest first (the others the newest first)."""
    if not can_read_queue(request.user):
        raise PermissionDenied(_("Only admins and executives see the tickets of everyone."))
    context = {
        "controls": queue_controls(request),
        "waiting_count": QUEUE_FILTERS["open"](Ticket.objects.all()).count(),
        "can_manage": can_manage(request.user),
    }
    return render(request, "projects/ticket_queue.html", context)


@login_required
@require_POST
def ticket_convert(request, pk):
    """Making a task of a ticket: in the chosen project, saved by the normal task path (views.save_new_task:
    change_status, every task rule), with the ticket's details and a copy of its file. The ticket stays open until
    the task is done."""
    from .views import save_new_task  # (the task pages' own function)

    ticket = get_object_or_404(visible_tickets(request).select_related("opened_by"), pk=pk)
    if not can_manage(request.user):
        raise PermissionDenied(_("Only admins make tasks of tickets."))
    if not ticket.is_open or ticket.task_id is not None:
        messages.error(request, _("This ticket is closed or already has a task."))
        return redirect(ticket)
    form = ConvertTicketForm(request.POST)
    if not form.is_valid():
        messages.error(request, " ".join(error for errors in form.errors.values() for error in errors))
        return redirect(ticket)
    opener = ticket.opened_by
    note = _("From the ticket of %(person)s, opened on %(date)s.") % {
        "person": opener or _("A deleted user"), "date": timezone.localtime(ticket.created_at).date()}
    task_form = TaskForm({
        "title": form.cleaned_data["title"],
        "description": "\n\n".join(part for part in (ticket.description, note) if part),
        "status": Task.Status.TODO, "priority": form.cleaned_data["priority"],
        "assignee": form.cleaned_data["assignee"].pk if form.cleaned_data["assignee"] else "",
        "due_date": form.cleaned_data["due_date"] or "", "parent": "", "weight": Task.Weight.SMALL,
    }, project=form.cleaned_data["project"], user=request.user)
    if not task_form.is_valid():
        messages.error(request, " ".join(error for errors in task_form.errors.values() for error in errors))
        return redirect(ticket)
    with transaction.atomic():
        task = save_new_task(request, task_form)
        if ticket.file:  # the ticket's file, copied among the task's files (each keeps its own copy)
            with ticket.file.open("rb") as source:
                Attachment.objects.create(task=task, uploaded_by=opener or request.user,
                                          file=ContentFile(source.read(), name=ticket.filename))
        ticket.task, ticket.converted_by, ticket.converted_at = task, request.user, timezone.now()
        ticket._history_user = request.user
        ticket.save()
    tell(request, Notification.Kind.TICKET_CONVERTED, ticket, [opener])
    return redirect(task)


@login_required
@require_POST
def ticket_close(request, pk):
    """Closing, with a reason: an admin (any open ticket) or the person who opened it."""
    ticket = get_object_or_404(visible_tickets(request).select_related("opened_by"), pk=pk)
    if not can_close(ticket, request.user):
        if not ticket.is_open:
            messages.error(request, _("This ticket is already closed."))
            return redirect(ticket)
        raise PermissionDenied(_("Only admins and the person who opened the ticket close it."))
    form = CloseTicketForm(request.POST)
    if not form.is_valid():
        messages.error(request, " ".join(error for errors in form.errors.values() for error in errors))
        return redirect(ticket)
    close(ticket, request.user, form.cleaned_data["reason"])
    messages.success(request, _('Ticket "%(title)s" closed.') % {"title": ticket.title})
    tell(request, Notification.Kind.TICKET_CLOSED, ticket, [ticket.opened_by], reason=ticket.close_reason)
    return redirect("ticket_queue" if can_read_queue(request.user) and not ticket.opened_by_id == request.user.pk
                    else "ticket_list")
