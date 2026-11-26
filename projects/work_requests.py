"""Requests (release 1.6, see docs/ROADMAP.md): something a person asks the IT team to do. Every rule about them is
here.

- Every active account except executives sends requests (a title, a description, one optional file with the same
  rules as a task's files), at most OPEN_REQUESTS_LIMIT waiting ("New") at a time.
- The person who sent a request sees only their own requests and their status: New, Accepted, Declined (with the
  reason) or Done (its task is done). Never the task, unless they are in its project's team anyway.
- Admins sort them, in one queue: they accept a request (it becomes a task in the project they choose, created by the
  normal task path, so every task rule applies) or decline it with a reason. Executives read the queue.
- The admins are told of every new request (the bell and an email); the person who sent it, when it is accepted,
  declined or done. These emails have no choice of their own: they always go (the person asked, or must sort it).
"""

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _

from .emails import email_request_event
from .forms import MAX_UPLOAD_MB, WorkRequestForm
from .models import Notification, WorkRequest

OPEN_REQUESTS_LIMIT = 10  # requests waiting ("New") per person at a time


# ---------- Who ----------


def can_submit(user):
    """Every active account except an executive (who changes nothing)."""
    return user.is_authenticated and user.is_active and not user.is_read_only


def can_sort(user):
    """Accept or decline: admins only, in one queue."""
    return user.is_admin


def can_read_queue(user):
    """The queue: admins, and executives (read-only)."""
    return user.sees_everything


def open_requests_of(user):
    return WorkRequest.objects.filter(submitted_by=user, status=WorkRequest.Status.NEW).count()


def visible_requests(request):
    return WorkRequest.objects.visible_to(request.user)


# ---------- Telling people ----------


def tell(request, kind, work_request, people, reason=""):
    """The bell and an email, for each of these people: not the person who did it, never a deactivated account.
    A mail server that is down only shows a warning: the request is saved anyway."""
    for person in people:
        if person is None or not person.is_active or person.pk == request.user.pk:
            continue
        Notification.objects.create(recipient=person, kind=kind, work_request=work_request, actor=request.user)
        if not email_request_event(kind, work_request, person, request.user, reason):
            messages.warning(
                request, _("The change is saved, but the email to %(person)s couldn't be sent.") % {"person": person}
            )


def tell_admins_of_new(request, work_request):
    admins = get_user_model().objects.filter(role=get_user_model().Role.ADMIN, is_active=True).order_by("pk")
    tell(request, Notification.Kind.REQUEST_NEW, work_request, admins)


# ---------- Pages ----------


@login_required
def request_list(request):
    """The requests the person sent, the newest first, with their status."""
    mine = WorkRequest.objects.filter(submitted_by=request.user).select_related("task")
    context = {
        "work_requests": mine,
        "can_submit": can_submit(request.user),
        "open_count": open_requests_of(request.user),
        "limit": OPEN_REQUESTS_LIMIT,
        "can_read_queue": can_read_queue(request.user),
    }
    return render(request, "projects/request_list.html", context)


@login_required
def request_new(request):
    if not can_submit(request.user):
        raise PermissionDenied(_("Your role can only read: nothing was changed."))
    at_limit = open_requests_of(request.user) >= OPEN_REQUESTS_LIMIT
    if request.method == "POST" and not at_limit:
        form = WorkRequestForm(request.POST, request.FILES)
        if form.is_valid():
            work_request = form.save(commit=False)
            work_request.submitted_by = request.user
            work_request._history_user = request.user
            work_request.save()
            messages.success(request, _('Request "%(title)s" sent. The IT team will sort it.')
                             % {"title": work_request.title})
            tell_admins_of_new(request, work_request)
            return redirect(work_request)
    else:
        form = WorkRequestForm()
    if at_limit:
        messages.error(request, _("You already have %(limit)s requests waiting to be sorted. Send a new one once "
                                  "one of them is sorted.") % {"limit": OPEN_REQUESTS_LIMIT})
    context = {"form": form, "at_limit": at_limit, "max_upload_mb": MAX_UPLOAD_MB}
    return render(request, "projects/request_form.html", context)


@login_required
def request_detail(request, pk):
    """One request: for the person who sent it, and for admins and executives."""
    work_request = get_object_or_404(visible_requests(request).select_related("submitted_by", "handled_by", "task"),
                                     pk=pk)
    context = {
        "work_request": work_request,
        "mine": work_request.submitted_by_id == request.user.pk,
        "can_read_queue": can_read_queue(request.user),
    }
    return render(request, "projects/request_detail.html", context)


@login_required
def request_file(request, pk):
    """A request's file, as a download, for the same people as the request."""
    work_request = get_object_or_404(visible_requests(request), pk=pk)
    if not work_request.file:
        raise Http404(_("This request has no file."))
    try:
        file = work_request.file.open("rb")
    except OSError:
        raise Http404(_("This file is missing from the server."))
    return FileResponse(file, as_attachment=True, filename=work_request.filename)
