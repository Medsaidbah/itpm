import json

from django import forms
from django.db.models import Q, Sum
from django.db.models.functions import Coalesce
from django.template.defaultfilters import floatformat
from django.utils.translation import gettext
from django.utils.translation import gettext_lazy as _

from accounts.models import User, people_who_can_work

from .blocking import BlockingReasonForm
from .models import Attachment, Comment, Project, Task, Ticket, weight_share

# The largest file people can upload, in megabytes
MAX_UPLOAD_MB = 10


def check_file(file):
    """The rule for every uploaded file (a task's files and, release 1.6, a request's): any kind of file, up to
    MAX_UPLOAD_MB. The pages give files out as downloads (and show only PDFs and pictures, read from their content)."""
    if file and file.size > MAX_UPLOAD_MB * 1024 * 1024:
        raise forms.ValidationError(
            gettext("This file is too big: files can be up to %(size)s MB.") % {"size": MAX_UPLOAD_MB}
        )
    return file


def ask_before_change(field, saved, question):
    """Release 1.6: the page asks `question` in the confirmation window (static/js/confirm.js) before the form is sent
    with this field changed from its saved value. In the question, {new} becomes the option chosen."""
    field.widget.attrs.update({"data-initial": "" if saved is None else saved, "data-confirm-change": question,
                               "data-confirm-yes": gettext("Yes, change")})


class BootstrapFormMixin:
    """Gives every field the CSS classes the Tabler design expects.
    Any form that lists this mixin first gets the same look."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            widget = field.widget
            if isinstance(widget, (forms.CheckboxInput, forms.CheckboxSelectMultiple, forms.RadioSelect)):
                css_class = "form-check-input"
            elif isinstance(widget, forms.Select):
                css_class = "form-select"
            else:
                css_class = "form-control"
            widget.attrs["class"] = f"{widget.attrs.get('class', '')} {css_class}".strip()

    def is_valid(self):
        valid = super().is_valid()
        # Fields with an error get a red border
        for name in self.errors:
            if name not in self.fields:
                continue  # an error about the whole form, not one field
            widget = self.fields[name].widget
            if isinstance(widget, (forms.CheckboxSelectMultiple, forms.RadioSelect)):
                continue  # lists of tick boxes get a red frame in the template instead
            if "is-invalid" not in widget.attrs["class"]:
                widget.attrs["class"] += " is-invalid"
        return valid


class ProjectForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = Project
        fields = ["name", "description", "status", "priority", "manager", "start_date", "end_date",
                  "kind", "partner", "budget"]
        labels = {
            "kind": _("Type"),
            "partner": _("External partner"),
            "budget": _("Budget (MRU)"),
            "name": _("Name"),
            "description": _("Description"),
            "status": _("Status"),
            "priority": _("Priority"),
            "manager": _("Manager"),
            "start_date": _("Start date"),
            "end_date": _("End date"),
        }
        widgets = {
            "description": forms.Textarea(attrs={"rows": 4}),
            # type="date" shows the browser's date picker, which needs dates as year-month-day
            "start_date": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
            "end_date": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
            # Whole MRU, never negative; a number reads left to right, even in Arabic
            "budget": forms.NumberInput(attrs={"min": 0, "step": 1, "dir": "ltr"}),
        }
        help_texts = {
            "partner": _("Only for an external project."),
        }

    def __init__(self, *args, user, **kwargs):
        """user: the person filling in the form."""
        super().__init__(*args, **kwargs)
        # The type (release 1.3) may be left out by a form opened before the update: the project then keeps its type
        self.fields["kind"].required = False
        # The budget (release 1.3): changed by admins and the manager; a co-manager sees it locked
        # (a locked field ignores any value sent). Nobody else edits a project, but the rule is checked anyway.
        if not self.instance.can_see_budget(user):
            del self.fields["budget"]
        elif not self.instance.can_change_budget(user):
            self.fields["budget"].disabled = True
            self.fields["budget"].help_text = _("Only the project's manager and admins can change the budget.")
        manager = self.fields["manager"]
        # Never an executive (release 1.2): they change nothing, so they can't manage a project
        manager.queryset = manager.queryset.exclude(role=User.Role.EXECUTIVE).order_by(
            "first_name", "last_name", "username")
        if not self.instance.can_change_manager(user):
            # Shown, but it can't be changed (Django ignores any other value sent for it).
            # So the list only holds the current manager: there is nothing else to choose.
            manager.disabled = True
            manager.queryset = manager.queryset.filter(pk=self.instance.manager_id)
            manager.help_text = _("Only admins can change the manager.")
        else:
            manager.help_text = _("The manager can edit the project, its tasks and its team.")
        if self.instance.pk:
            # Release 1.6: the page asks before a changed manager or status is saved (static/js/confirm.js)
            ask_before_change(manager, self.instance.manager_id,
                              gettext("Change the project's manager? The current manager stays in the team, as a member."))
            ask_before_change(self.fields["status"], self.instance.status,
                              gettext("Change the project's status to “%(status)s”?") % {"status": "{new}"})


    def clean_kind(self):
        return self.cleaned_data.get("kind") or self.instance.kind or Project.Kind.UNSPECIFIED


class ProjectDeleteForm(BootstrapFormMixin, forms.Form):
    """Deleting a project can't be undone, so its name must be typed again to confirm."""

    name = forms.CharField(
        label=_("Type the project's name to confirm"),
        max_length=200,
        error_messages={"required": _("Type the project's name to confirm.")},
    )

    def __init__(self, *args, project, **kwargs):
        super().__init__(*args, **kwargs)
        self.project = project
        self.fields["name"].widget.attrs["autocomplete"] = "off"

    def clean_name(self):
        # The spaces before and after are left out (by Django); everything else must be the same
        if self.cleaned_data["name"] != self.project.name.strip():
            raise forms.ValidationError(_("This isn't the project's name. Type it exactly as it is written above."))
        return self.cleaned_data["name"]


class TaskForm(BootstrapFormMixin, BlockingReasonForm):
    class Meta:
        model = Task
        fields = [
            "title", "description", "status", "priority", "assignee",
            "start_date", "due_date", "parent", "is_milestone", "depends_on", "weight",
        ]
        widgets = {
            "description": forms.Textarea(attrs={"rows": 4}),
            "start_date": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
            "due_date": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
            # A list of tick boxes instead of a list where you need Ctrl+click
            "depends_on": forms.CheckboxSelectMultiple,
        }
        labels = {
            "title": _("Title"),
            "description": _("Description"),
            "status": _("Status"),
            "priority": _("Priority"),
            "assignee": _("Assigned to"),
            "start_date": _("Start date"),
            "due_date": _("Due date"),
            "parent": _("Main task"),
            "is_milestone": _("This task is a milestone"),
            "weight": _("Weight"),
            "depends_on": _("Waits for"),
        }
        help_texts = {
            "parent": _("Pick a main task to make this a subtask of it."),
            "depends_on": _("Tick the tasks that must be done before this one can start."),
            "weight": _("How much this task counts in the project's progress."),
        }

    def __init__(self, *args, project, user, **kwargs):
        """project: the task's project. user: the person filling in the form."""
        super().__init__(*args, **kwargs)
        # The project comes from the page address, not from the form
        self.instance.project = project
        # For the page only: the reason field is shown when the status is changed to Blocked
        # (the rule itself is checked on the server, see BlockingReasonForm)
        self.status_before = self.instance.status if self.instance.pk else ""
        # The weight (release 1.4) may be left out by a form opened before the update: the task keeps its weight
        self.fields["weight"].required = False
        # Release 1.6: the approval rules need the person saving (BlockingReasonForm.clean); a new task can't start
        # as "Awaiting approval", so that status isn't offered for it
        self.status_user = user
        if not self.instance.pk:
            self.fields["status"].choices = [
                choice for choice in self.fields["status"].choices if choice[0] != Task.Status.AWAITING]
        if self.instance.pk:
            # Release 1.6: the page asks before a changed status is saved (static/js/confirm.js)
            ask_before_change(self.fields["status"], self.instance.status,
                              gettext("Change this task's status to “%(status)s”?") % {"status": "{new}"})

        # Only this project's tasks can be chosen, and never the task itself. Release 1.6: never an archived task,
        # but the archived tasks this one already waits for stay ticked (saving the form keeps the links)
        others = project.tasks.select_related("parent")
        if self.instance.pk:
            others = others.exclude(pk=self.instance.pk)
        kept_links = self.instance.depends_on.filter(archived_at__isnull=False) if self.instance.pk else Task.objects.none()

        self.fields["parent"].queryset = others.filter(parent__isnull=True, archived_at__isnull=True)
        self.fields["parent"].empty_label = _("None (this is a main task)")
        self.fields["depends_on"].queryset = others.filter(Q(archived_at__isnull=True) | Q(pk__in=kept_links))
        # Show subtasks as "Main task › Subtask", so tasks with the same name can be told apart
        self.fields["depends_on"].label_from_instance = (
            lambda task: f"{task.parent} › {task}" if task.parent_id else str(task)
        )
        self.set_assignee_choices(project, user)
        self.set_share_preview(project)

    def set_share_preview(self, project):
        """Release 1.6: the preview next to the weight, the task's share of the project's weight (weight_share()) with
        the weight chosen now. The page swaps it when another weight is chosen (data-shares: the text for each
        weight, the project's other tasks as they are)."""
        others = project.tasks.filter(archived_at__isnull=True)
        if self.instance.pk:
            others = others.exclude(pk=self.instance.pk)
        total = others.aggregate(total=Coalesce(Sum("weight"), 0))["total"]
        texts = {}
        for value in Task.Weight.values:
            share = floatformat(weight_share(value, total + value), -1)  # like the pages: 12.5, 25 (12,5 in French)
            texts[value] = gettext("%(share)s%% of the project") % {"share": share}
        self.fields["weight"].widget.attrs["data-shares"] = json.dumps(texts)
        try:
            chosen = int(self["weight"].value())
        except (TypeError, ValueError):  # left out by a form opened before release 1.4: the task keeps its weight
            chosen = self.instance.weight
        self.share_preview = texts.get(chosen) or texts[Task.Weight.SMALL]

    def clean_weight(self):
        return self.cleaned_data.get("weight") or self.instance.weight or Task.Weight.SMALL

    def set_assignee_choices(self, project, user):
        """Who the task can be given to (only people whose account is active):
        - the people in the project's team;
        - the person the task is assigned to now, even if they left the team,
          so that saving the task never takes it away from them;
        - admins can choose anyone: a person outside the team joins it when the task is saved."""
        field = self.fields["assignee"]
        field.empty_label = _("Unassigned")
        # Active people, never executives (release 1.2): they read everything and are given nothing to do
        people = people_who_can_work().order_by("first_name", "last_name", "username")

        if not user.is_admin:
            allowed = Q(pk__in=project.team_queryset().values("pk"))
            if self.instance.assignee_id:
                allowed |= Q(pk=self.instance.assignee_id)
            field.queryset = people.filter(allowed)
            field.help_text = _(
                "Only people in this project's team are listed. People are added to the team on the project page."
            )
            field.error_messages["invalid_choice"] = _("Choose someone in the project's team.")
            return

        # Admins: everyone, in two groups in the list: the team first, then the others
        field.queryset = people
        team = set(project.team_queryset().values_list("pk", flat=True))
        in_team = [(person.pk, str(person)) for person in people if person.pk in team]
        others = [(person.pk, str(person)) for person in people if person.pk not in team]
        groups = [(_("In the team"), in_team), (_("Not in the team: they will join it"), others)]
        field.choices = [("", field.empty_label)] + [(label, options) for label, options in groups if options]
        field.help_text = _(
            "As an admin, you can choose anyone. A person outside the team joins the team when you save."
        )

    def clean_depends_on(self):
        chosen = self.cleaned_data["depends_on"]
        if self.instance.pk:
            # Refuse loops, like "A waits for B" while "B waits for A"
            for task in chosen:
                if task.waits_for(self.instance):
                    raise forms.ValidationError(
                        gettext('"%(task)s" already waits for this task, so this task can\'t wait for it.')
                        % {"task": task}
                    )
        return chosen


class TeamMemberForm(BootstrapFormMixin, forms.Form):
    """The "Add to the team" box on the project page."""

    person = forms.ModelChoiceField(
        queryset=None,  # set below, for each project
        empty_label=_("Choose a person…"),
        error_messages={
            "required": _("Choose a person to add to the team."),
            "invalid_choice": _(
                "This person can't be added: they are in the team already, or their account is deactivated."
            ),
        },
    )

    def __init__(self, *args, project, **kwargs):
        super().__init__(*args, **kwargs)
        # People whose account is active and who aren't in the team yet; never executives (release 1.2)
        self.fields["person"].queryset = (
            people_who_can_work()
            .exclude(pk__in=project.team_queryset().values("pk"))
            .order_by("first_name", "last_name", "username")
        )


class CommentForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = Comment
        fields = ["body"]
        widgets = {"body": forms.Textarea(attrs={"rows": 3, "placeholder": _("Write a comment…")})}
        labels = {"body": _("Comment")}
        error_messages = {"body": {"required": _("Write something before sending a comment.")}}

    def clean_body(self):
        # Only blocking a task writes a comment that starts with the marker, so it can't be imitated
        body = self.cleaned_data["body"]
        if body.lstrip().startswith(Comment.BLOCKING_MARKER.strip()):
            raise forms.ValidationError(
                _('A comment can\'t start with "%(marker)s": the app uses it to mark the reasons for blocking.')
                % {"marker": Comment.BLOCKING_MARKER.strip()}
            )
        # Release 1.6: the same for the reasons a task is sent back
        if body.lstrip().startswith(Comment.SENT_BACK_MARKER.strip()):
            raise forms.ValidationError(
                _("A comment can't start with “%(marker)s”: the app uses it to mark the reasons for sending back.")
                % {"marker": Comment.SENT_BACK_MARKER.strip()}
            )
        return body


class AttachmentForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = Attachment
        fields = ["file"]
        labels = {"file": _("File")}
        error_messages = {"file": {"required": _("Choose a file before clicking Upload.")}}

    def clean_file(self):
        return check_file(self.cleaned_data["file"])


class TicketForm(BootstrapFormMixin, forms.ModelForm):
    """Release 1.6: a new ticket (projects/tickets.py). Its file follows the rule of a task's files."""

    class Meta:
        model = Ticket
        fields = ["title", "description", "file"]
        labels = {"title": _("What do you need?"), "description": _("Details"), "file": _("File (optional)")}
        help_texts = {"description": _("Say what you need, for whom, and by when if it matters.")}
        widgets = {"description": forms.Textarea(attrs={"rows": 5})}
        error_messages = {"title": {"required": _("Say in a few words what you need.")}}

    def clean_file(self):
        return check_file(self.cleaned_data.get("file"))


class ConvertTicketForm(BootstrapFormMixin, forms.Form):
    """Release 1.6: the task an admin makes from a ticket (projects/tickets.py). The task form's own rules are checked
    too, when the task is made."""

    project = forms.ModelChoiceField(
        queryset=Project.objects.not_archived().order_by("name"), label=_("Project"),
        error_messages={"required": _("Choose the project the task goes in.")},
    )
    title = forms.CharField(max_length=200, label=_("Task"))
    assignee = forms.ModelChoiceField(queryset=people_who_can_work().order_by("first_name", "last_name", "username"),
                                      required=False, label=_("Assigned to"), empty_label=_("Unassigned"),
                                      help_text=_("A person outside the project's team joins it."))
    due_date = forms.DateField(required=False, label=_("Due date"),
                               widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"))
    priority = forms.ChoiceField(choices=Task._meta.get_field("priority").choices, initial="medium",
                                 label=_("Priority"))


class CloseTicketForm(BootstrapFormMixin, forms.Form):
    reason = forms.CharField(label=_("Why is it closed?"), widget=forms.Textarea(attrs={"rows": 3}),
                             help_text=_("The person who opened the ticket reads it."),
                             error_messages={"required": _("Say why the ticket is closed.")})

    def clean_reason(self):
        reason = self.cleaned_data["reason"].strip()
        if not reason:
            raise forms.ValidationError(_("Say why the ticket is closed."))
        return reason
