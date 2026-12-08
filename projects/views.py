from datetime import date, timedelta

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Count, F, Prefetch, Q, Sum
from django.db.models.functions import TruncWeek
from django.http import FileResponse, Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext as _
from django.utils.translation import ngettext, pgettext
from django.views.decorators.http import require_POST

from .activity import get_events
from .approval import SENT_BACK_FIELD, awaiting_since
from .archive import (
    ArchiveRefused,
    archive_project,
    archive_task,
    can_archive_project,
    can_archive_task,
    can_delete_project,
    can_delete_task,
    can_restore_project,
    can_restore_task,
    delete_problem,
    delete_project,
    delete_task,
    restore_problem,
    restore_project,
    restore_task,
)
from .blocking import EXPECTED_END_FIELD, REASON_FIELD
from .emails import email_new_assignee
from .forms import (
    MAX_UPLOAD_MB,
    AttachmentForm,
    CommentForm,
    ProjectDeleteForm,
    ProjectForm,
    TaskForm,
    TeamMemberForm,
)
from .models import Attachment, Comment, Notification, Project, ProjectMember, Task, active_people, late_tasks
from .notifications import notify_assigned, tell_project_event
from .listing import Filter, Group, ListControls, Sort
from .money import format_mru
from .previews import HEAD_SIZE, PREVIEW_HEADERS, preview_type
from .schedule import BEHIND_SCHEDULE_MARGIN
from .status import StatusRefused, change_status, read_expected_end, take_new_status

# ---------- Who sees what ----------
# People only see the projects they manage or whose team they are in; admins see all of them
# (the rule is written once, in models.py: Project.objects.visible_to). Every page below gets its
# projects, tasks, comments and files through these two helpers, so someone outside a project
# gets "Page not found" for anything in it, as if it didn't exist.


def visible_projects(request):
    """The projects the person who is logged in can see."""
    return Project.objects.visible_to(request.user)


def visible_tasks(request):
    """The tasks of the projects the person who is logged in can see."""
    return Task.objects.visible_to(request.user)


@login_required
def home(request):
    """The first page people see after logging in."""
    today = timezone.localdate()

    # Open tasks assigned to the person who is logged in,
    # leaving out projects that are completed or cancelled
    my_open_tasks = (
        visible_tasks(request).not_archived()  # (release 1.6: never an archived task)
        .filter(assignee=request.user, project__status__in=Project.ACTIVE_STATUSES)
        .exclude(status=Task.Status.DONE)
        .select_related("project")
    )

    context = {
        "active_projects": visible_projects(request).not_archived().filter(status__in=Project.ACTIVE_STATUSES).count(),
        "open_tasks": my_open_tasks.count(),
        "overdue_tasks": my_open_tasks.late().count(),  # the one late rule (models.late_tasks)
        # The next 5 tasks by due date; tasks without a date come last
        "next_tasks": my_open_tasks.with_lateness().order_by(F("due_date").asc(nulls_last=True))[:5],
        "project_cards": project_cards(request),
        "margin": BEHIND_SCHEDULE_MARGIN,
    }
    return render(request, "home.html", context)


def project_cards(request):
    """The home page's "Projects at a glance": how many projects the person can see in each status, and how
    many are late, behind schedule or have a blocked task. Each card links to the project list showing exactly
    those projects (the same filters as filter_projects). Cancelled projects are never counted.
    The number of queries doesn't depend on the number of projects. Archived projects aren't counted (release 1.6)."""
    projects = visible_projects(request).not_archived()
    shown = [Project.Status.PLANNED, Project.Status.IN_PROGRESS, Project.Status.ON_HOLD, Project.Status.COMPLETED]
    per_status = dict(
        projects.filter(status__in=shown).values_list("status").annotate(count=Count("id")).order_by()
    )
    cards = [
        {"filter": status, "label": Project.Status(status).label, "count": per_status.get(status, 0),
         "color": Project.STATUS_COLORS[status]}
        for status in shown
    ]
    attention = [("late", "red", "ti-alert-triangle"), ("behind", "orange", "ti-clock-exclamation"),
                 ("blocked", "red", "ti-hand-stop")]
    labels = dict(attention_choices())
    for key, color, icon in attention:
        cards.append({"filter": key, "label": labels[key], "count": ATTENTION_FILTERS[key](projects).count(),
                      "color": color, "icon": icon, "attention": True})
    return cards


def filter_projects(request):
    """The search box and status filter of the project list.
    The list page and its Excel export both use this, so they always show the same projects."""
    projects = visible_projects(request)

    # ?status=... in the address: "active" (the default), "all", one status, or one of the projects that
    # need attention: "late", "behind" (behind schedule) or "blocked" (the home page's cards link to these).
    # Release 1.6: "archived" shows the archived projects, and only them; every other choice leaves them out.
    status = request.GET.get("status", "active")
    if status == "archived":
        projects = projects.archived()
    else:
        projects = projects.not_archived()
    if status in ("all", "archived"):
        pass
    elif status in Project.Status.values:
        projects = projects.filter(status=status)
    elif status in ATTENTION_FILTERS:
        projects = ATTENTION_FILTERS[status](projects)
    else:
        status = "active"
        projects = projects.filter(status__in=Project.ACTIVE_STATUSES)

    # ?q=... in the address: part of a project name
    query = request.GET.get("q", "").strip()
    if query:
        projects = projects.filter(name__icontains=query)
    # The counts come last: behind_schedule() fetches counts of its own, which can't be added twice
    return projects.with_task_counts().select_related("manager"), status, query


# The list's filters for the projects that need attention (see ProjectQuerySet)
ATTENTION_FILTERS = {
    "late": lambda projects: projects.late(),
    "behind": lambda projects: projects.behind_schedule(),
    "blocked": lambda projects: projects.with_blocked_task(),
}


def attention_choices():
    """The list's filters for the projects that need attention, with the words people see."""
    return [
        ("late", _("Late")),
        ("behind", _("Behind schedule")),
        ("blocked", pgettext("projects with a blocked task", "Blocked")),
    ]


def project_list_controls(request):
    """Release 1.6: the project list's other filters (manager, type, priority), its sorts and groups (projects/listing.py),
    on top of its search and status filter (filter_projects). The page and its Excel export both use this."""
    from django.db.models import Case, IntegerField, Value, When

    projects, status, query = filter_projects(request)
    projects = projects.annotate(
        priority_rank=priority_rank(),
        status_rank=Case(*(When(status=value, then=Value(rank)) for rank, value in enumerate(Project.Status.values)),
                         default=Value(9), output_field=IntegerField()))
    managers = get_user_model().objects.filter(managed_projects__in=visible_projects(request)).distinct().order_by(
        "first_name", "last_name", "username")
    filters = [
        Filter("manager", _("Manager"), lambda: [(person.pk, str(person)) for person in managers],
               lambda rows, value: rows.filter(manager_id=value)),
        Filter("kind", _("Type"), lambda: Project.Kind.choices, lambda rows, value: rows.filter(kind=value)),
        Filter("priority", _("Priority"), lambda: Project._meta.get_field("priority").choices,
               lambda rows, value: rows.filter(priority=value)),
    ]
    sorts = [
        Sort("name", _("Project"), ("name",)),
        Sort("priority", _("Priority"), ("priority_rank",)),
        Sort("manager", _("Manager"), ("manager__first_name", "manager__last_name")),
        Sort("end", _("End date"), ("end_date",)),
    ]
    groups = [
        Group("status", _("Status"), ("status_rank",), lambda project: project.get_status_display()),
        Group("manager", _("Manager"), ("manager__first_name", "manager__last_name", "manager_id"),
              lambda project: str(project.manager)),
        Group("kind", _("Type"), ("kind",), lambda project: project.get_kind_display()),
        Group("priority", _("Priority"), ("priority_rank",), lambda project: project.get_priority_display()),
    ]
    controls = ListControls(request, projects, filters=filters, sorts=sorts, groups=groups,
                            extra_params=("status", "q"), prefetch=("members",))
    return controls, status, query


@login_required
def project_list(request):
    """The projects people can see, with a search box, a status filter, and (release 1.6) more filters, sorts and
    groups."""
    controls, status, query = project_list_controls(request)
    context = {
        "controls": controls,
        # The teams come in one extra query for the page shown (the Team column)
        "projects": controls.results.prefetch_related("members"),
        "status": status,
        "query": query,
        "status_choices": Project.Status.choices,
        "attention_choices": attention_choices(),
        # False when the person isn't in any project yet (and not because of the filters)
        "has_projects": visible_projects(request).exists(),
    }
    return render(request, "projects/project_list.html", context)


@login_required
def project_detail(request, pk):
    """One project: its details, progress, team, tasks and recent activity."""
    project = get_object_or_404(visible_projects(request).with_task_counts().select_related("manager"), pk=pk)
    # Main tasks only; each one brings along its subtasks and the tasks it waits for.
    # Sorted by due date: the order people choose by dragging only applies on the board.
    tasks = (
        project.tasks.filter(parent__isnull=True, archived_at__isnull=True)  # (release 1.6: not the archived ones)
        .select_related("assignee")
        .with_lateness()  # the late ones in red (release 1.6: models.late_tasks), in the same query
        .order_by("due_date", "id")
        .prefetch_related(
            "depends_on",
            Prefetch(
                "subtasks",
                queryset=Task.objects.filter(archived_at__isnull=True).select_related("assignee").with_lateness()
                .prefetch_related("depends_on")
                .order_by("due_date", "id"),
            ),
        )
    )
    # Release 1.6: the tasks archived on their own, at the bottom of the page, read-only, each with "Restore"
    archived_tasks = list(project.tasks.filter(archived_at__isnull=False).select_related("archived_by", "parent")
                          .order_by("-archived_at", "id"))
    for task in archived_tasks:
        task.restorable = can_restore_task(task, request.user)
    # The team, with each person's open tasks in this project (counted in one query)
    team = project.team()
    open_tasks = dict(
        project.tasks.filter(archived_at__isnull=True).exclude(status=Task.Status.DONE)
        .values_list("assignee")
        .annotate(count=Count("id"))
        .order_by()
    )
    co_managers = project.co_manager_ids()
    for person in team:
        person.open_tasks = open_tasks.get(person.pk, 0)
        person.is_co_manager = person.pk in co_managers
    can_manage_team = project.can_manage_team(request.user)
    team_form = TeamMemberForm(project=project) if can_manage_team else None

    # The last 5 things that happened in this project (the Activity page shows everything)
    recent_activity, _older_than = get_events(viewer=request.user, project=project, limit=5)
    context = {
        "project": project,
        "tasks": tasks,
        "archived_tasks": archived_tasks,
        "can_archive": can_archive_project(project, request.user),
        "restore_url": reverse("project_restore", args=[project.pk]) if can_restore_project(project, request.user) else "",
        "delete_url": reverse("project_delete", args=[project.pk]) if can_delete_project(project, request.user) else "",
        "team": team,
        "can_manage_team": can_manage_team,
        "can_give_manager_role": project.can_give_manager_role(request.user),
        "team_form": team_form,
        # False when everyone is in the team already
        "people_to_add": team_form is not None and team_form.fields["person"].queryset.exists(),
        "can_edit": project.can_edit(request.user),
        # Release 1.3: the budget, only for the people of Project.can_see_budget
        "can_see_budget": project.can_see_budget(request.user),
        "recent_activity": recent_activity,
    }
    return render(request, "projects/project_detail.html", context)


@login_required
def project_create(request):
    if not request.user.is_admin:
        raise PermissionDenied(_("Only admins can create projects."))

    if request.method == "POST":
        form = ProjectForm(request.POST, user=request.user)
        if form.is_valid():
            project = form.save()
            messages.success(request, _('Project "%(name)s" created.') % {"name": project.name})
            tell_project_event(request, Notification.Kind.MANAGER, project, project.manager)
            return redirect(project)
    else:
        # Suggest the person creating the project as its manager
        form = ProjectForm(user=request.user, initial={"manager": request.user})

    return render(request, "projects/project_form.html", {"form": form})


@login_required
def project_edit(request, pk):
    project = get_object_or_404(visible_projects(request), pk=pk)
    if not project.can_edit(request.user):
        raise PermissionDenied(_("Only the project's manager and admins can edit this project."))

    if request.method == "POST":
        previous_manager = project.manager  # read it now: checking the form changes the project
        form = ProjectForm(request.POST, instance=project, user=request.user)
        if form.is_valid():
            project.saved_by = request.user
            form.save()
            messages.success(request, _("Changes saved."))
            if project.manager_id != previous_manager.pk:  # tell the new manager, and the one who steps down
                tell_project_event(request, Notification.Kind.MANAGER, project, project.manager)
                tell_project_event(request, Notification.Kind.MANAGER_ENDED, project, previous_manager)
            # A new manager: the previous one stays in the team, as a member (see Project.save)
            if project.kept_in_team:
                stays = _("%(person)s stays in the team, as a member.") % {"person": project.kept_in_team}
                messages.info(request, stays)
            return redirect(project)
    else:
        form = ProjectForm(instance=project, user=request.user)

    return render(request, "projects/project_form.html", {"form": form, "project": project})


@login_required
def project_delete(request, pk):
    """Admins delete archived projects (release 1.6, projects/archive.py); admins and the project's manager delete a
    project nothing was added to yet (the owner's second points, 2026-12-08). A page asks to type the project's name
    first; the project is deleted when that page is sent with the right name."""
    project = get_object_or_404(visible_projects(request), pk=pk)
    problem = delete_problem(project, request.user)
    if problem:
        raise PermissionDenied(problem)

    # The page to go back to (like Administration > Projects), given by the link as ?next=...
    # Only addresses on this site are accepted, so a link can't send people elsewhere.
    next_page = request.POST.get("next") or request.GET.get("next", "")
    if not url_has_allowed_host_and_scheme(next_page, allowed_hosts={request.get_host()},
                                           require_https=request.is_secure()):
        next_page = ""

    if request.method == "POST":
        form = ProjectDeleteForm(request.POST, project=project)
        if form.is_valid():
            name = project.name
            # Its tasks, comments, files and team go with it. The history keeps a trace:
            # admins still see "deleted the project" on the Activity page.
            delete_project(project, by=request.user)
            messages.success(request, _('Project "%(name)s" deleted.') % {"name": name})
            return redirect(next_page or "project_list")
    else:
        form = ProjectDeleteForm(project=project)

    context = {
        "project": project,
        "form": form,
        "next": next_page,
        "task_count": project.tasks.count(),
        "comment_count": Comment.objects.filter(task__project=project).count(),
        "file_count": Attachment.objects.filter(task__project=project).count(),
        "team_count": len(project.team()),
    }
    return render(request, "projects/project_confirm_delete.html", context)


# ---------- The project's team ----------
# The project's manager and the admins add people to the team and remove them.


@login_required
@require_POST
def team_add(request, pk):
    project = get_object_or_404(visible_projects(request), pk=pk)
    if not project.can_manage_team(request.user):
        raise PermissionDenied(_("Only the project's manager and admins can change its team."))

    form = TeamMemberForm(request.POST, project=project)
    if form.is_valid():
        person = form.cleaned_data["person"]
        if project.add_to_team(person, added_by=request.user):
            tell_project_event(request, Notification.Kind.ADDED_TO_TEAM, project, person)
        messages.success(request, _("%(person)s is now in the team.") % {"person": person})
    else:
        messages.error(request, " ".join(form.errors["person"]))
    # Back to the top of the project page, where the message is shown (the team is just below)
    return redirect(project)


@login_required
@require_POST
def team_remove(request, pk, user_pk):
    project = get_object_or_404(visible_projects(request), pk=pk)
    if not project.can_manage_team(request.user):
        raise PermissionDenied(_("Only the project's manager and admins can change its team."))
    membership = get_object_or_404(ProjectMember.objects.select_related("user"), project=project, user_id=user_pk)
    person = membership.user
    if person.pk == project.manager_id:
        messages.error(
            request, _("%(person)s is the project's manager: the manager is always in the team.") % {"person": person}
        )
        return redirect(project)

    if membership.is_manager:
        messages.error(
            request,
            _("%(person)s is a co-manager. Take away the manager role first, then remove them from the team.")
            % {"person": person},
        )
        return redirect(project)

    # The person's open tasks must first go to someone else, so nobody is left with tasks
    # in a project they're not part of. Finished tasks don't count: they keep the person's name.
    open_count = project.open_tasks_of(person).count()
    if open_count:
        messages.error(
            request,
            ngettext(
                "%(person)s still has %(count)d open task in this project. "
                "Give it to someone else (or finish it), then remove %(person)s from the team.",
                "%(person)s still has %(count)d open tasks in this project. "
                "Give them to someone else (or finish them), then remove %(person)s from the team.",
                open_count,
            ) % {"person": person, "count": open_count},
        )
    else:
        membership.delete()  # recorded in the history, so the Activity page shows it
        messages.success(request, _("%(person)s is no longer in the team.") % {"person": person})
    return redirect(project)


@login_required
@require_POST
def team_manager(request, pk, user_pk):
    """Gives the manager role to a team member (manager=1), or takes it away (manager=0).
    The project's own manager and admins do both; a co-manager may only give up their own role."""
    project = get_object_or_404(visible_projects(request), pk=pk)
    membership = get_object_or_404(ProjectMember.objects.select_related("user"), project=project, user_id=user_pk)
    person = membership.user
    make_manager = request.POST.get("manager") == "1"

    giving_up_own_role = (not make_manager and person.pk == request.user.pk and project.is_co_manager(person)
                          and not project.is_archived)  # (release 1.6: an archived project's team doesn't change)
    if not (project.can_give_manager_role(request.user) or giving_up_own_role):
        raise PermissionDenied(_("Only the project's manager and admins can give the manager role."))
    if person.pk == project.manager_id:
        messages.error(request, _("%(person)s is the project's manager already.") % {"person": person})
        return redirect(project)
    if make_manager and not person.is_active:
        messages.error(
            request, _("%(person)s's account is deactivated, so they can't be a manager.") % {"person": person}
        )
        return redirect(project)

    if membership.is_manager != make_manager:
        membership.is_manager = make_manager
        membership.save()  # recorded in the history, so the Activity page shows it
        kind = Notification.Kind.CO_MANAGER if make_manager else Notification.Kind.CO_MANAGER_ENDED
        tell_project_event(request, kind, project, person)  # (nothing when somebody gives up their own role)
    if make_manager:
        messages.success(request, _("%(person)s is now a co-manager of this project.") % {"person": person})
    else:
        messages.success(request, _("%(person)s is no longer a co-manager.") % {"person": person})
    return redirect(project)


# ---------- Tasks ----------


def status_buttons(task, user):
    """The status buttons of a task's page, as (status sent, label, kind). kind: "current" (the task's status, not a
    button), "blocked" (opens the blocking dialog), "send_back" (opens the "Send back" dialog) or "submit".
    With approval off (release 1.6) and no task awaiting: one button per status but "Awaiting approval", as before.
    In a project that asks for approval, "Done" becomes "Ask for approval" for the people who don't approve; a task
    awaiting approval only has "Approve" and "Send back", for the people who approve (projects/approval.py)."""
    project = task.project
    if task.status == Task.Status.AWAITING:
        buttons = [(task.status, task.get_status_display(), "current")]
        if project.can_approve(user):
            buttons += [(Task.Status.DONE, _("Approve"), "submit"), (Task.Status.IN_PROGRESS, _("Send back"), "send_back")]
        return buttons
    ask_instead = project.requires_approval and not project.can_approve(user)
    buttons = []
    for value, label in Task.Status.choices:
        if value == Task.Status.AWAITING:
            continue
        if value == task.status:
            buttons.append((value, label, "current"))
        elif value == Task.Status.BLOCKED:
            buttons.append((value, label, "blocked"))
        elif value == Task.Status.DONE and ask_instead:
            buttons.append((Task.Status.AWAITING, _("Ask for approval"), "submit"))
        else:
            buttons.append((value, label, "submit"))
    return buttons


@login_required
def task_detail(request, pk):
    """One task: its details, status buttons, subtasks, dependencies, comments and files."""
    task = get_object_or_404(visible_tasks(request).select_related("project", "parent", "assignee").with_lateness(),
                             pk=pk)

    # "task__project" comes along so can_delete() needs no extra database queries
    comments = list(task.comments.select_related("author", "task__project"))
    for comment in comments:
        comment.deletable = comment.can_delete(request.user)
    attachments = list(
        task.attachments.select_related("uploaded_by", "task__project").order_by("uploaded_at")
    )
    for attachment in attachments:
        attachment.deletable = attachment.can_delete(request.user)

    context = {
        "task": task,
        # Release 1.6: an archived subtask is only listed on an archived main task's page
        "subtasks": (task.subtasks if task.archived_at else task.subtasks.filter(archived_at__isnull=True))
        .select_related("assignee").with_lateness()
        .prefetch_related("depends_on")
        .order_by("due_date", "id"),
        "depends_on": task.depends_on.select_related("assignee"),
        "needed_by": task.blocking.select_related("assignee"),
        # Release 1.6: the buttons follow the project's approval option, and when approval was asked
        "status_buttons": status_buttons(task, request.user),
        "awaiting_since": awaiting_since(task) if task.status == Task.Status.AWAITING else None,
        "can_approve": task.project.can_approve(request.user),
        # Release 1.6: archiving (projects/archive.py)
        "can_archive": can_archive_task(task, request.user),
        "restore_url": reverse("task_restore", args=[task.pk]) if can_restore_task(task, request.user) else "",
        "delete_url": reverse("task_delete", args=[task.pk]) if can_delete_task(task, request.user) else "",
        "restore_problem": restore_problem(task) if task.archived_at else None,
        "can_edit": task.can_edit(request.user),
        "can_update_status": task.can_update_status(request.user),
        "can_contribute": task.can_contribute(request.user),
        # Release 1.6: "People on this task" (the responsible person, then the people of the subtasks)
        "people_on_task": task.people_on_task(),
        # Release 1.5: the open block (empty for a task blocked before 1.5, or not blocked) and the earlier ones
        "open_block": task.blocks.filter(ended_at__isnull=True).select_related("started_by").first(),
        "earlier_blocks": list(task.blocks.filter(ended_at__isnull=False).select_related("started_by", "ended_by")[:5]),
        "task_status_url": reverse("task_status", args=[task.pk]),  # where the blocking dialog sends its reason
        "comments": comments,
        "attachments": attachments,
        "comment_form": CommentForm(),
        "attachment_form": AttachmentForm(),
        "max_upload_mb": MAX_UPLOAD_MB,
    }
    return render(request, "projects/task_detail.html", context)


def tell_new_assignee(request, task, previous_assignee_id):
    """After a task is saved: tell the person it was just given to (the bell, and an email).
    No email when the task was already theirs, or when people give a task to themselves."""
    if task.assignee_id in (None, previous_assignee_id, request.user.pk):
        return
    notify_assigned(task, assigned_by=request.user)  # the bell, whatever happens to the email
    if not email_new_assignee(task, assigned_by=request.user):
        messages.warning(
            request, _("The task is saved, but the email to %(person)s couldn't be sent.") % {"person": task.assignee}
        )


def tell_if_joined_team(request, task):
    """After a task is saved: say so if its person was just put in the project's team
    (when an admin gives a task to someone outside the team, or a finished task is opened again)."""
    if task.joined_team:
        messages.info(request, _("%(person)s is now in the team of this project.") % {"person": task.assignee})


def save_new_task(request, form):
    """The one way a new task is saved, from a valid TaskForm: the new task form, and (release 1.6) making a task of
    a ticket (projects/tickets.py). The status is given by change_status (projects/status.py): it saves the
    task, its links and the reason it is blocked, together or not at all, with every task rule. Then the page's
    messages, and the bell and email of the person it is given to."""
    task = form.save(commit=False)
    change_status(task, take_new_status(task), by=request.user, reason=form.blocking_reason or "",
                  expected_end=form.blocking_expected_end, save_related=form.save_m2m)
    messages.success(request, _('Task "%(title)s" created.') % {"title": task.title})
    tell_if_joined_team(request, task)
    tell_new_assignee(request, task, previous_assignee_id=None)
    return task


@login_required
def task_create(request, project_pk):
    project = get_object_or_404(visible_projects(request), pk=project_pk)
    if not project.can_edit(request.user):
        raise PermissionDenied(_("Only the project's manager and admins can add tasks."))

    if request.method == "POST":
        form = TaskForm(request.POST, project=project, user=request.user)
        if form.is_valid():
            return redirect(save_new_task(request, form))
    else:
        # "Add subtask" links end with ?parent=<number of the main task>
        form = TaskForm(project=project, user=request.user, initial={"parent": request.GET.get("parent")})

    return render(request, "projects/task_form.html", {"form": form, "project": project})


@login_required
def task_edit(request, pk):
    task = get_object_or_404(visible_tasks(request).select_related("project"), pk=pk)
    if not task.can_edit(request.user):
        raise PermissionDenied(_("Only the project's manager and admins can edit tasks."))

    if request.method == "POST":
        previous_assignee_id = task.assignee_id  # read it now: checking the form changes the task
        form = TaskForm(request.POST, instance=task, project=task.project, user=request.user)
        if form.is_valid():
            def tell_people():  # this page's messages and emails, before any "unblocked" warning (as before)
                messages.success(request, _("Changes saved."))
                tell_if_joined_team(request, task)
                tell_new_assignee(request, task, previous_assignee_id)

            form.save(commit=False)
            # The status is given by change_status (projects/status.py): it saves the task, its links and the reason
            # it is blocked together, then tells the people whose task was waiting for this one when it becomes Done
            change_status(task, take_new_status(task), by=request.user, reason=form.blocking_reason or "",
                          expected_end=form.blocking_expected_end, request=request, notify=True,
                          save_related=form.save_m2m, after_save=tell_people)
            return redirect(task)
    else:
        form = TaskForm(instance=task, project=task.project, user=request.user)

    context = {"form": form, "project": task.project, "task": task}
    return render(request, "projects/task_form.html", context)


@login_required
@require_POST
def task_status(request, pk):
    """The status buttons on a task's page send their choice here."""
    task = get_object_or_404(visible_tasks(request).select_related("project"), pk=pk)
    if not task.can_update_status(request.user):
        raise PermissionDenied(
            _("Only the person assigned to this task, the project's manager and admins can change its status.")
        )

    new_status = request.POST.get("status")
    if new_status not in Task.Status.values:
        messages.error(request, _("Unknown status."))
    elif new_status != task.status:
        def tell_people():  # this page's messages, before any "unblocked" warning (as before)
            messages.success(
                request, _('"%(title)s" is now %(status)s.') % {"title": task.title, "status": task.get_status_display()}
            )
            tell_if_joined_team(request, task)

        try:
            # projects/status.py: the reason rule, the approval rules (release 1.6), the save, the reason as a
            # comment, the "unblocked" and approval notifications
            change_status(task, new_status, by=request.user, reason=request.POST.get(REASON_FIELD), request=request,
                          expected_end=read_expected_end(request.POST.get(EXPECTED_END_FIELD)),
                          sent_back_reason=request.POST.get(SENT_BACK_FIELD), notify=True, after_save=tell_people)
        except StatusRefused as refused:
            messages.error(request, refused.message)  # nothing is changed

    # A button can ask to come back to its own page (like My tasks) with a "next" field.
    # Only addresses on this site are accepted, so a link can't send people elsewhere.
    next_page = request.POST.get("next")
    if next_page and url_has_allowed_host_and_scheme(
        next_page, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return redirect(next_page)
    return redirect(task)


# ---------- Archiving (release 1.6, projects/archive.py) ----------


@login_required
@require_POST
def project_archive(request, pk):
    project = get_object_or_404(visible_projects(request), pk=pk)
    try:
        archive_project(project, by=request.user)
    except ArchiveRefused as refused:
        raise PermissionDenied(refused.message)
    messages.success(request, _('Project "%(name)s" archived. It is read-only now; the project list shows it under '
                                '"Archived".') % {"name": project.name})
    return redirect(project)


@login_required
@require_POST
def project_restore(request, pk):
    project = get_object_or_404(visible_projects(request), pk=pk)
    try:
        restore_project(project, by=request.user)
    except ArchiveRefused as refused:
        raise PermissionDenied(refused.message)
    messages.success(request, _('Project "%(name)s" restored.') % {"name": project.name})
    return redirect(project)


@login_required
@require_POST
def task_archive(request, pk):
    task = get_object_or_404(visible_tasks(request).select_related("project"), pk=pk)
    try:
        archive_task(task, by=request.user)
    except ArchiveRefused as refused:
        raise PermissionDenied(refused.message)
    messages.success(request, _('Task "%(title)s" archived. It is read-only now; the project\'s page lists it under '
                                '"Archived tasks".') % {"title": task.title})
    return redirect(task)


@login_required
@require_POST
def task_restore(request, pk):
    task = get_object_or_404(visible_tasks(request).select_related("project", "parent"), pk=pk)
    problem = restore_problem(task) if task.archived_at else None
    if problem:
        messages.error(request, problem)  # nothing is changed
        return redirect(task)
    try:
        restore_task(task, by=request.user)
    except ArchiveRefused as refused:
        raise PermissionDenied(refused.message)
    messages.success(request, _('Task "%(title)s" restored.') % {"title": task.title})
    return redirect(task)


@login_required
def task_delete(request, pk):
    """Shows a confirmation page first; the task is only deleted when that page is sent. Release 1.6: admins delete
    an archived task (projects/archive.py); the people who may archive a task delete it while nothing was added to it
    yet (the owner's second points, 2026-12-08). Everything else is archived instead."""
    task = get_object_or_404(visible_tasks(request).select_related("project"), pk=pk)
    problem = delete_problem(task, request.user)
    if problem:
        raise PermissionDenied(problem)

    if request.method == "POST":
        project = task.project
        title = task.title
        delete_task(task, by=request.user)  # its subtasks, comments and files are deleted with it
        messages.success(request, _('Task "%(title)s" deleted.') % {"title": title})
        return redirect(project)

    return render(request, "projects/task_confirm_delete.html", {"task": task})


# ---------- Comments and files ----------
# Everyone who can see a task (its project's team and the admins) can comment on it and add files.


@login_required
@require_POST
def comment_add(request, task_pk):
    task = get_object_or_404(visible_tasks(request), pk=task_pk)
    if not task.can_contribute(request.user):
        raise PermissionDenied(_("Your role can only read: nothing was changed."))
    form = CommentForm(request.POST)
    if not form.is_valid():
        messages.error(request, " ".join(form.errors["body"]))  # empty, or starting with the blocking marker
        return redirect(task)
    comment = form.save(commit=False)  # build the comment, but don't save it yet...
    comment.task = task  # ...because the task and the author come from the page, not the form
    comment.author = request.user
    comment.save()
    # "#comments" scrolls the page down to the comments
    return redirect(f"{task.get_absolute_url()}#comments")


@login_required
@require_POST
def comment_delete(request, pk):
    comment = get_object_or_404(
        Comment.objects.filter(task__in=visible_tasks(request)).select_related("task__project"), pk=pk
    )
    if not comment.can_delete(request.user):
        raise PermissionDenied(_("You can only delete your own comments."))
    comment.delete()
    return redirect(f"{comment.task.get_absolute_url()}#comments")


@login_required
@require_POST
def attachment_add(request, task_pk):
    task = get_object_or_404(visible_tasks(request), pk=task_pk)
    if not task.can_contribute(request.user):
        raise PermissionDenied(_("Your role can only read: nothing was changed."))
    # Files arrive in request.FILES, separately from the other form fields
    form = AttachmentForm(request.POST, request.FILES)
    if not form.is_valid():
        messages.error(request, " ".join(form.errors["file"]))
        return redirect(task)
    attachment = form.save(commit=False)
    attachment.task = task
    attachment.uploaded_by = request.user
    attachment.save()
    return redirect(f"{task.get_absolute_url()}#files")


@login_required
@require_POST
def attachment_delete(request, pk):
    attachment = get_object_or_404(
        Attachment.objects.filter(task__in=visible_tasks(request)).select_related("task__project"), pk=pk
    )
    if not attachment.can_delete(request.user):
        raise PermissionDenied(_("You can only delete files you uploaded."))
    attachment.delete()  # the file on the disk is deleted too (see models.py)
    return redirect(f"{attachment.task.get_absolute_url()}#files")


@login_required
def attachment_download(request, path):
    """Every uploaded file is downloaded through here, so only people who can see the task get it.
    Only files that belong to an attachment are given out, nothing else from the disk."""
    attachment = get_object_or_404(Attachment.objects.filter(task__in=visible_tasks(request)), file=path)
    try:
        file = attachment.file.open("rb")
    except OSError:
        raise Http404(_("This file is missing from the server."))
    # as_attachment=True: the browser saves the file instead of opening it inside the app,
    # so an uploaded web page can't run inside our site
    return FileResponse(file, as_attachment=True, filename=attachment.filename)


@login_required
def attachment_preview(request, pk):
    """A PDF or a picture, shown inside the browser (the PDF viewer, or a thumbnail on the task's page).
    The same people as for the download get it, and only for the five kinds of file of projects/previews.py,
    recognised from the file's first bytes. Everything else gets "Page not found": it can only be downloaded."""
    attachment = get_object_or_404(Attachment.objects.filter(task__in=visible_tasks(request)), pk=pk)
    try:
        file = attachment.file.storage.open(attachment.file.name, "rb")
    except OSError:
        raise Http404(_("This file is missing from the server."))
    content_type = preview_type(file.read(HEAD_SIZE))  # from what the file contains, never from its name
    if content_type is None:
        file.close()
        raise Http404(_("This file can't be shown in the browser. Download it instead."))
    file.seek(0)
    # No as_attachment: "inline", so the browser shows the file instead of saving it. The exact type is given,
    # so the browser doesn't guess it from the name.
    response = FileResponse(file, content_type=content_type, filename=attachment.filename)
    for header, value in PREVIEW_HEADERS.items():
        response[header] = value
    return response


# ---------- Kanban board ----------


@login_required
def project_board(request, pk):
    """The project's tasks as cards in four columns, one column per status."""
    project = get_object_or_404(visible_projects(request), pk=pk)
    # Cards keep the order people chose by dragging ("position"), then their due date
    # The subtasks and their people come with the cards in one more query (release 1.6), not one query per card
    # (release 1.6: not the archived tasks; nobody moves the cards of an archived project)
    tasks = project.tasks.filter(archived_at__isnull=True).select_related("assignee", "parent") \
        .with_lateness().prefetch_related(
            "depends_on", Prefetch("subtasks", queryset=Task.objects.filter(archived_at__isnull=True)
                                   .select_related("assignee")))
    cards_by_status = {status: [] for status in Task.Status.values}
    approver = project.can_approve(request.user)
    for task in tasks:
        task.project = project  # the page's project: its co-managers are read once, not once per card
        # Only the people who may change a task's status can drag its card; a card awaiting approval, only the
        # people who approve (release 1.6)
        task.movable = task.can_update_status(request.user) and (task.status != Task.Status.AWAITING or approver)
        # Release 1.6: the people of a main task's subtasks, after its own person's picture
        task.subtask_people = active_people(task.subtasks.all(), leave_out=task.assignee)
        cards_by_status[task.status].append(task)

    # Release 1.6: the "Awaiting approval" column only in a project that asks for approval, or while a task awaits
    shown = [status for status in Task.Status.values
             if status != Task.Status.AWAITING or project.requires_approval or cards_by_status[status]]
    context = {
        "project": project,
        "columns": [(status, label, cards_by_status[status]) for status, label in Task.Status.choices if status in shown],
    }
    return render(request, "projects/project_board.html", context)


@login_required
@require_POST
def task_move(request, pk):
    """After a drag-and-drop, the board sends the card's new column (its status)
    and the new order of the cards in that column. The answer is JSON, not a page."""
    task = get_object_or_404(visible_tasks(request).select_related("project"), pk=pk)
    if not task.can_update_status(request.user):
        return JsonResponse({"error": _("You can only move tasks assigned to you.")}, status=403)
    new_status = request.POST.get("status")
    if new_status not in Task.Status.values:
        return JsonResponse({"error": _("Unknown status.")}, status=400)

    if new_status != task.status:
        try:
            # projects/status.py: the reason rule, the approval rules (release 1.6: sending back isn't done here),
            # the save (recorded in the history), the reason as a comment, and the "unblocked" and approval
            # notifications without a warning on the next page (the board stays on its page)
            change_status(task, new_status, by=request.user, reason=request.POST.get(REASON_FIELD), request=request,
                          expected_end=read_expected_end(request.POST.get(EXPECTED_END_FIELD)), notify=True, warn=False)
        except StatusRefused as refused:
            # Nothing is changed, not even the order of the cards: the board puts the card back
            return JsonResponse({"error": refused.message}, status=400)

    # Save each card's place in the column (0 = top). Only cards of this project and column count.
    order = [int(task_id) for task_id in request.POST.getlist("order") if task_id.isdigit()]
    places = {task_id: place for place, task_id in enumerate(order)}
    cards = list(Task.objects.filter(project=task.project, status=new_status, pk__in=places, archived_at__isnull=True))
    for card in cards:
        card.position = places[card.pk]
    Task.objects.bulk_update(cards, ["position"])  # the order isn't recorded in the history

    # Tell the board which cards are late or waiting now, so it can update their look
    project_tasks = Task.objects.filter(project=task.project, archived_at__isnull=True).order_by()
    late = project_tasks.late()  # the one late rule (models.late_tasks)
    waiting = project_tasks.filter(
        depends_on__in=Task.objects.exclude(status=Task.Status.DONE).filter(archived_at__isnull=True))
    return JsonResponse({
        "overdue_ids": list(late.values_list("pk", flat=True)),
        "waiting_ids": list(waiting.values_list("pk", flat=True).distinct()),
    })


# ---------- Gantt chart (timeline) ----------


def gantt_words():
    """The words that the chart writes itself (always in English), in the language of the page.
    The keys are the English words; the script puts the translations on the chart's buttons."""
    # The first text of pgettext() tells translators what these short words are
    return {
        "Today": _("Today"),
        "Mode": pgettext("timeline: the list of zoom levels", "Mode"),
        "Hour": pgettext("timeline zoom level", "Hour"),
        "Quarter Day": pgettext("timeline zoom level", "Quarter Day"),
        "Half Day": pgettext("timeline zoom level", "Half Day"),
        "Day": pgettext("timeline zoom level", "Day"),
        "Week": pgettext("timeline zoom level", "Week"),
        "Month": pgettext("timeline zoom level", "Month"),
        "Year": pgettext("timeline zoom level", "Year"),
        "open_task": _("Open task"),
        "refused": _("The server refused the change."),
        "not_saved": _("The new dates weren't saved. {error} The page will reload."),
    }


@login_required
def project_gantt(request, pk):
    """The project's tasks as bars on a timeline, from their start date to their due date."""
    project = get_object_or_404(visible_projects(request), pk=pk)
    tasks = list(project.tasks.filter(archived_at__isnull=True).select_related("assignee")  # (release 1.6)
                 .prefetch_related("depends_on"))

    # A task needs at least one date to be drawn; the others are listed under the chart
    dated = [task for task in tasks if task.start_date or task.due_date]
    undated = [task for task in tasks if not (task.start_date or task.due_date)]
    dated_ids = {task.pk for task in dated}

    def first_day(task):
        return task.start_date or task.due_date

    # Rows: main tasks by date, each one followed by its subtasks
    main_tasks = sorted((t for t in dated if t.parent_id is None or t.parent_id not in dated_ids),
                        key=lambda t: (first_day(t), t.pk))
    rows = []
    for main in main_tasks:
        rows.append(main)
        rows.extend(sorted((t for t in dated if t.parent_id == main.pk), key=lambda t: (first_day(t), t.pk)))

    chart_tasks = []
    for task in rows:
        start = task.start_date or task.due_date  # one date only: a one-day bar
        end = task.due_date or task.start_date
        prefix = "◆ " if task.is_milestone else ("↳ " if task.parent_id in dated_ids else "")
        chart_tasks.append({
            "id": str(task.pk),
            "name": prefix + task.title,
            "start": start.isoformat(),
            "end": end.isoformat(),
            "progress": 0,
            # Arrows: only to tasks that are on the chart too
            "dependencies": ", ".join(str(d.pk) for d in task.depends_on.all() if d.pk in dated_ids),
            "custom_class": f"status-{task.status}",  # colors the bar (see the page's styles)
            "status": task.get_status_display(),
            "assignee": str(task.assignee or _("Unassigned")),
            # The arrow points to the end date: to the left in Arabic, which reads right to left
            "dates": _("%(start)s → %(end)s") % {
                "start": date_format(start, _("d M Y")), "end": date_format(end, _("d M Y")),
            },
            "url": task.get_absolute_url(),
            "dates_url": reverse("task_dates", args=[task.pk]),
        })

    today = timezone.localdate()
    spans_today = any(first_day(t) <= today <= (t.due_date or t.start_date) for t in dated)
    context = {
        "project": project,
        "chart_tasks": chart_tasks,
        "chart_words": gantt_words(),
        "undated": undated,
        "can_edit": project.can_edit(request.user),
        # Open the chart on today if a task is running now, otherwise on the first task
        "scroll_to": "today" if spans_today else "start",
    }
    return render(request, "projects/project_gantt.html", context)


@login_required
@require_POST
def task_dates(request, pk):
    """After a bar is dragged or stretched, the chart sends the task's new dates here."""
    task = get_object_or_404(visible_tasks(request).select_related("project", "parent"), pk=pk)
    if not task.can_edit(request.user):
        return JsonResponse({"error": _("Only the project's manager and admins can change dates.")}, status=403)
    try:
        task.start_date = date.fromisoformat(request.POST["start_date"])
        task.due_date = date.fromisoformat(request.POST["due_date"])
    except (KeyError, ValueError):
        return JsonResponse({"error": _("These dates aren't valid.")}, status=400)
    try:
        task.clean()  # the same rules as the task form, like "the due date can't be before the start"
    except ValidationError as error:
        return JsonResponse({"error": " ".join(error.messages)}, status=400)
    task.saved_by = request.user
    task.save()  # recorded in the history
    return JsonResponse({"start_date": task.start_date.isoformat(), "due_date": task.due_date.isoformat()})


# ---------- My tasks ----------


@login_required
def my_tasks(request):
    """Everything assigned to the person who is logged in, sorted by when it's due."""
    today = timezone.localdate()
    open_tasks = (
        visible_tasks(request).not_archived()  # (release 1.6)
        .filter(assignee=request.user, project__status__in=Project.ACTIVE_STATUSES)
        .exclude(status=Task.Status.DONE)
        .select_related("project", "parent")
        .prefetch_related("depends_on")
        .with_lateness()
        .order_by("due_date", "id")
    )
    sections = {"overdue": [], "this_week": [], "later": [], "no_date": []}
    approves = {}  # project id -> may the person approve there (asked once per project, not once per task)
    for task in open_tasks:
        # Release 1.6: in a project that asks for approval, the one-click "Done" asks for approval instead (for the
        # people who don't approve); a task awaiting approval has no button
        if task.project.requires_approval and task.project_id not in approves:
            approves[task.project_id] = task.project.can_approve(request.user)
        task.ask_approval = task.project.requires_approval and not approves[task.project_id]
        if task.due_date is None:
            sections["no_date"].append(task)
        elif task.is_overdue:
            sections["overdue"].append(task)
        elif task.due_date <= today + timedelta(days=6):  # (also a task awaiting approval asked in time, release 1.6)
            sections["this_week"].append(task)
        else:
            sections["later"].append(task)

    recently_done = (
        visible_tasks(request).not_archived().filter(
            assignee=request.user,
            status=Task.Status.DONE,
            completed_at__gte=timezone.now() - timedelta(days=14),
        )
        .select_related("project")
        .order_by("-completed_at")[:10]
    )
    context = {
        "sections": [
            ("overdue", _("Overdue"), "ti-alert-triangle text-danger", sections["overdue"]),
            ("this_week", _("Due in the next 7 days"), "ti-calendar-event", sections["this_week"]),
            ("later", _("Later"), "ti-calendar", sections["later"]),
            ("no_date", _("No due date"), "ti-calendar-off", sections["no_date"]),
        ],
        "open_count": sum(len(tasks) for tasks in sections.values()),
        "recently_done": recently_done,
    }
    return render(request, "projects/my_tasks.html", context)


# ---------- Tasks: every task the person can see, filtered, sorted and grouped (release 1.6) ----------


def priority_rank():
    """Critical first, then high, medium, low (the stored values aren't in that order)."""
    from django.db.models import Case, IntegerField, Value, When

    return Case(*(When(priority=value, then=Value(rank)) for rank, value in
                  enumerate(["critical", "high", "medium", "low"])), default=Value(9), output_field=IntegerField())


def status_rank():
    """The statuses in the order of the board."""
    from django.db.models import Case, IntegerField, Value, When

    return Case(*(When(status=value, then=Value(rank)) for rank, value in enumerate(Task.Status.values)),
                default=Value(9), output_field=IntegerField())


def task_list_controls(request):
    """The controls of the Tasks page. Its rows: the tasks of the projects the person can see, never archived ones.
    Every choice of a filter comes from those rows (projects, people), so nothing else is ever listed."""
    today = timezone.localdate()
    base = visible_tasks(request).not_archived().select_related("project", "assignee", "parent").with_lateness()
    base = base.annotate(priority_rank=priority_rank(), status_rank=status_rank())
    states = {
        "open": lambda tasks: tasks.exclude(status=Task.Status.DONE),
        "late": lambda tasks: tasks.late(),
        "done": lambda tasks: tasks.filter(status=Task.Status.DONE),
        "all": lambda tasks: tasks,
    }
    dues = {
        "week": lambda tasks: tasks.filter(due_date__gte=today, due_date__lte=today + timedelta(days=6)),
        "later": lambda tasks: tasks.filter(due_date__gt=today + timedelta(days=6)),
        "none": lambda tasks: tasks.filter(due_date__isnull=True),
    }
    people = get_user_model().objects.filter(pk__in=base.values("assignee")).order_by("first_name", "last_name",
                                                                                       "username")
    filters = [
        Filter("state", _("State"), lambda: [("open", _("Open")), ("late", _("Late")), ("done", Task.Status.DONE.label),
                                             ("all", _("All tasks"))],
               lambda tasks, value: states[value](tasks), default="open"),
        Filter("project", _("Project"),
               lambda: visible_projects(request).not_archived().order_by("name").values_list("pk", "name"),
               lambda tasks, value: tasks.filter(project_id=value)),
        Filter("assignee", _("Assigned to"), lambda: [("none", _("Unassigned"))] + [(p.pk, str(p)) for p in people],
               lambda tasks, value: tasks.filter(assignee__isnull=True) if value == "none"
               else tasks.filter(assignee_id=value)),
        Filter("status", _("Status"), lambda: Task.Status.choices, lambda tasks, value: tasks.filter(status=value)),
        Filter("priority", _("Priority"), lambda: Task._meta.get_field("priority").choices,
               lambda tasks, value: tasks.filter(priority=value)),
        Filter("due", _("Due date"), lambda: [("week", _("In the next 7 days")), ("later", _("Later")),
                                              ("none", _("No due date"))],
               lambda tasks, value: dues[value](tasks)),
        Filter("milestone", _("Milestones"), lambda: [("yes", _("Milestones only"))],
               lambda tasks, value: tasks.filter(is_milestone=True)),
        Filter("projects", _("Projects"), lambda: [("active", _("Active projects only"))],
               lambda tasks, value: tasks.filter(project__status__in=Project.ACTIVE_STATUSES)),
    ]
    sorts = [
        Sort("title", _("Task"), ("title",)),
        Sort("project", _("Project"), ("project__name",)),
        Sort("status", _("Status"), ("status_rank",)),
        Sort("assignee", _("Assigned to"), ("assignee__first_name", "assignee__last_name")),
        Sort("priority", _("Priority"), ("priority_rank",)),
        Sort("due", _("Due date"), ("due_date",)),
    ]
    groups = [
        Group("status", _("Status"), ("status_rank",), lambda task: task.get_status_display()),
        Group("project", _("Project"), ("project__name", "project_id"), lambda task: task.project.name),
        Group("assignee", _("Assigned to"), ("assignee__first_name", "assignee__last_name", "assignee_id"),
              lambda task: str(task.assignee) if task.assignee else _("Unassigned")),
        Group("priority", _("Priority"), ("priority_rank",), lambda task: task.get_priority_display()),
    ]
    return ListControls(request, base, filters=filters, search=("title",), sorts=sorts, default_sort="due",
                        groups=groups)


@login_required
def task_list(request):
    return render(request, "projects/task_list.html", {"controls": task_list_controls(request)})


# ---------- Dashboard ----------


@login_required
def dashboard(request):
    """The big picture: numbers, workload, and what needs attention.
    Admins see all the projects; everyone else sees the projects they are part of."""
    today = timezone.localdate()
    projects = visible_projects(request).not_archived()  # (release 1.6: nothing archived on the Dashboard)
    tasks = visible_tasks(request).not_archived()
    active_projects = projects.filter(status__in=Project.ACTIVE_STATUSES)
    open_tasks = tasks.filter(project__status__in=Project.ACTIVE_STATUSES).exclude(status=Task.Status.DONE)
    overdue_tasks = open_tasks.late()  # the one late rule (models.late_tasks)

    # Workload: each person's open tasks, split into late and on time (one query)
    rows = (
        open_tasks.values("assignee")
        .annotate(total=Count("id"), late=Count("id", filter=late_tasks()))
        .order_by("-total")
    )
    names = {user.pk: str(user) for user in get_user_model().objects.filter(pk__in=[r["assignee"] for r in rows])}
    # Release 1.6: each person's bar opens their open tasks on the Tasks page
    tasks_url = reverse("task_list")
    workload = [
        {"name": names[r["assignee"]], "on_time": r["total"] - r["late"], "late": r["late"],
         "url": f"{tasks_url}?assignee={r['assignee']}&projects=active"}
        for r in rows if r["assignee"]
    ]
    unassigned = [r for r in rows if not r["assignee"]]
    if unassigned:  # unassigned work goes last
        r = unassigned[0]
        workload.append({"name": _("Unassigned"), "on_time": r["total"] - r["late"], "late": r["late"],
                         "url": f"{tasks_url}?assignee=none&projects=active"})

    # Tasks finished per week, for the last 8 weeks (weeks start on Monday)
    first_monday = today - timedelta(days=today.weekday(), weeks=7)
    finished = (
        tasks.filter(completed_at__date__gte=first_monday)
        .annotate(week=TruncWeek("completed_at"))
        .values("week")
        .annotate(count=Count("id"))
        .order_by()
    )
    per_week = {row["week"].date(): row["count"] for row in finished}
    weeks = [first_monday + timedelta(weeks=i) for i in range(8)]
    done_per_week = [{"week": date_format(week, _("d M")), "count": per_week.get(week, 0)} for week in weeks]

    # Active projects that are late, behind schedule (see projects/schedule.py) or have overdue tasks.
    # Worst first: the most overdue tasks, then late before behind schedule.
    needs_attention = [
        project
        for project in projects.with_task_counts()
        .filter(status__in=Project.ACTIVE_STATUSES)
        .select_related("manager")
        if project.delay or project.task_overdue
    ]
    needs_attention.sort(key=lambda project: (-project.task_overdue, project.delay != "late"))

    oldest_overdue = list(overdue_tasks.select_related("project", "assignee").order_by("due_date", "id")[:10])
    for task in oldest_overdue:
        task.days_late = (today - task.due_date).days

    # Release 1.6: each number opens the list it counts (the project list, the Tasks page)
    projects_url, tasks_url = reverse("project_list"), reverse("task_list")
    kpis = [
        {"label": _("Active projects"), "value": active_projects.count(), "url": projects_url},
        {"label": _("Late projects"), "value": active_projects.filter(end_date__lt=today).count(), "warn": True,
         "url": f"{projects_url}?status=late"},
        # Behind schedule and not late (the same rule as the project list and the home page)
        {"label": _("Behind schedule"), "value": projects.behind_schedule().count(), "warn": True,
         "url": f"{projects_url}?status=behind"},
        {"label": _("Open tasks"), "value": open_tasks.count(), "url": f"{tasks_url}?projects=active"},
        {"label": _("Overdue tasks"), "value": overdue_tasks.count(), "warn": True,
         "url": f"{tasks_url}?state=late&projects=active"},
        {"label": _("Done in the last 30 days"),
         "value": tasks.filter(completed_at__gte=timezone.now() - timedelta(days=30)).count()},
    ]
    # Release 1.3: the budget of the active projects, for admins and executives only (who may see every budget)
    if request.user.sees_everything:
        money = active_projects.aggregate(total_budget=Sum("budget"),
                                          with_budget=Count("id", filter=Q(budget__isnull=False)), total=Count("id"))
        note = ngettext("%(with_budget)s of %(total)s active project has a budget",
                        "%(with_budget)s of %(total)s active projects have a budget", money["total"]) % money
        kpis += [
            {"label": _("Budget of the active projects"), "value": format_mru(money["total_budget"] or 0), "note": note,
             "url": projects_url},
        ]
    context = {
        # The headline numbers; "warn" adds a warning icon when the number isn't zero
        "kpis": kpis,
        "workload": workload,
        "done_per_week": done_per_week,
        "needs_attention": needs_attention,
        "oldest_overdue": oldest_overdue,
    }
    return render(request, "projects/dashboard.html", context)
