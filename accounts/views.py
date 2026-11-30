"""People: your own profile, the page of a person, profile pictures, and the language switch."""

from django.contrib import messages
from django.contrib.auth import views as auth_views
from django.contrib.auth.decorators import login_required
from django.contrib.messages.views import SuccessMessageMixin
from django.core.cache import cache
from django.db.models import Q
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse, reverse_lazy
from django.utils import translation
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views.decorators.http import require_POST

from projects.contributions import figures_for, figures_scope
from projects.emails import email_password_changed
from projects.models import Notification, Project, Task, people_visible_to

from .forms import (
    FeedbackForm,
    NotificationPreferencesForm,
    ProfileForm,
    StyledPasswordChangeForm,
    StyledPasswordResetForm,
    StyledSetPasswordForm,
)
from .middleware import LANGUAGE_CODES, remember_language
from .models import Feedback, User


@login_required
def profile(request):
    """My profile: the picture and the phone number can be changed here.
    The names and the email are changed by an admin (emails are sent to that address)."""
    # A fresh copy of the person: if the form has a mistake, the rest of the page isn't affected
    me = User.objects.get(pk=request.user.pk)
    if request.method == "POST":
        form = ProfileForm(request.POST, request.FILES, instance=me)
        if form.is_valid():
            form.save()
            # The message appears on the next page: in the language the person just chose (if they changed it)
            with translation.override(me.get_language()):
                messages.success(request, _("Your profile is saved."))
            return redirect("profile")
    else:
        form = ProfileForm(instance=me)
    preferences = NotificationPreferencesForm(instance=me)
    return render(request, "accounts/profile.html", {"form": form, "preferences": preferences})


@login_required
@require_POST
def notification_settings(request):
    """The tick boxes of "Email notifications" in My profile."""
    me = User.objects.get(pk=request.user.pk)
    form = NotificationPreferencesForm(request.POST, instance=me)
    form.save()  # four tick boxes: there is nothing to refuse
    messages.success(request, _("Your email choices are saved."))
    return redirect("profile")


class PasswordChangeView(SuccessMessageMixin, auth_views.PasswordChangeView):
    """Change my password: the old one first, then the new one twice."""

    template_name = "accounts/password_change.html"
    form_class = StyledPasswordChangeForm
    success_url = reverse_lazy("profile")
    success_message = gettext_lazy("Your password is changed.")

    def get_context_data(self, **kwargs):
        # Someone with a temporary password sees why they are here, and can't go anywhere else
        return super().get_context_data(forced=self.request.user.must_change_password, **kwargs)

    def form_valid(self, form):
        self.was_forced = self.request.user.must_change_password  # read it before the new password is saved
        response = super().form_valid(form)
        email_password_changed(self.request.user)
        return response

    def get_success_url(self):
        # After choosing their own password, the first time: the app opens. Otherwise: back to the profile.
        return reverse("home") if self.was_forced else str(self.success_url)


@login_required
def person_detail(request, pk):
    """A person's page: their details and their projects. Only for the people who may see it
    (admins, the person, and the people they share a project with); for others it doesn't exist."""
    person = get_object_or_404(people_visible_to(request.user), pk=pk)
    # Their projects, among the ones the person who is logged in can see (admins: all of them)
    projects = Project.objects.visible_to(request.user).select_related("manager").order_by("name")

    # Their contribution in figures, only for the people allowed to see it (projects/contributions.py):
    # themselves and admins (all their work), a manager of some of their projects (only those projects)
    scope = figures_scope(request.user, person)
    # An executive does no project work (release 1.2): no figures for them, they would always be zero
    shown = scope.shows_figures and not person.is_executive
    figures = figures_for([person.pk], scope)[person.pk] if shown else None
    # For a manager: the projects they manage with this person in the team (one activity link each)
    shared_projects = (
        scope.projects.filter(Q(manager=person) | Q(memberships__user=person)).distinct().order_by("name")
        if figures and not scope.everything else None
    )
    context = {
        "figures": figures,
        "figures_limited": figures is not None and not scope.everything,
        "shared_projects": shared_projects,
        "person": person,
        # (release 1.6: not the archived projects and tasks)
        "managed_projects": projects.not_archived().filter(manager=person),
        "member_projects": projects.not_archived().filter(memberships__user=person).exclude(manager=person),
        "open_tasks": Task.objects.visible_to(request.user).not_archived()
        .filter(assignee=person)
        .exclude(status=Task.Status.DONE)
        .select_related("project")
        .with_lateness()  # the late ones in red (release 1.6)
        .order_by("due_date", "id"),
    }
    return render(request, "accounts/person_detail.html", context)


@login_required
def person_picture(request, pk):
    """A person's picture, for the people who may see their profile."""
    person = get_object_or_404(people_visible_to(request.user).exclude(picture=""), pk=pk)
    try:
        file = person.picture.open("rb")
    except OSError:
        raise Http404(_("This picture is missing from the server."))
    response = FileResponse(file, content_type="image/jpeg")
    response["Cache-Control"] = "private, max-age=86400"  # the browser keeps it for a day
    return response


@require_POST
def set_language(request):
    """The language switch, in the user menu and on the login page. The choice is saved in the
    person's profile (when they are logged in) and in the browser, then the same page opens again."""
    language = request.POST.get("language")
    # Back to the page the switch was on. Only addresses on this site are accepted.
    next_page = request.POST.get("next", "")
    if not url_has_allowed_host_and_scheme(next_page, allowed_hosts={request.get_host()},
                                           require_https=request.is_secure()):
        next_page = reverse_lazy("home")
    response = redirect(next_page)
    if language in LANGUAGE_CODES:
        if request.user.is_authenticated:
            User.objects.filter(pk=request.user.pk).update(language=language)
        remember_language(response, language)
    return response


class PasswordResetView(auth_views.PasswordResetView):
    """Forgot my password: the page where the work email address is typed."""

    template_name = "registration/password_reset_form.html"
    form_class = StyledPasswordResetForm
    success_url = reverse_lazy("password_reset_done")


class PasswordResetDoneView(auth_views.PasswordResetDoneView):
    template_name = "registration/password_reset_done.html"


class PasswordResetConfirmView(auth_views.PasswordResetConfirmView):
    """The page the email link opens: the new password, twice."""

    template_name = "registration/password_reset_confirm.html"
    form_class = StyledSetPasswordForm
    success_url = reverse_lazy("password_reset_complete")
    post_reset_login = False  # the person logs in with the new password

    def form_valid(self, form):
        response = super().form_valid(form)
        email_password_changed(form.user)
        return response


class PasswordResetCompleteView(auth_views.PasswordResetCompleteView):
    template_name = "registration/password_reset_complete.html"


FEEDBACK_PER_HOUR = 5  # how many remarks one person can send in an hour (so a mistake or a script can't flood)


@login_required
def feedback(request):
    """Give feedback: rate the app from 1 to 5 stars and say what you think. Open to everyone who is logged in."""
    if request.method == "POST":
        form = FeedbackForm(request.POST, request.FILES)
        key = f"feedback-sent-{request.user.pk}"
        if form.is_valid():
            sent = cache.get(key, 0)
            if sent >= FEEDBACK_PER_HOUR:
                form.add_error(None, _("You sent several remarks in the last hour. Please try again later."))
            else:
                note = form.save(commit=False)
                if not form.cleaned_data["anonymous"]:
                    note.author = request.user
                note.save()
                cache.set(key, sent + 1, 3600)
                messages.success(request, _("Thank you! Your feedback was sent to the administrators."))
                # Release 1.6: the admins see it in their bell (not the person who sent it, if an admin)
                for admin in User.objects.filter(role=User.Role.ADMIN, is_active=True).exclude(pk=request.user.pk):
                    Notification.objects.create(recipient=admin, kind=Notification.Kind.FEEDBACK_NEW, feedback=note,
                                                actor=note.author)
                return redirect(note.page or "home")
    else:
        came_from = request.GET.get("from", "")
        if not url_has_allowed_host_and_scheme(
            came_from, allowed_hosts={request.get_host()}, require_https=request.is_secure()
        ):
            came_from = ""
        form = FeedbackForm(initial={"page": came_from})
    return render(request, "accounts/feedback.html", {"form": form})


@login_required
def my_feedback(request):
    """Release 1.6: the remarks the person sent with their name, whether they were read, and the admins' replies."""
    notes = Feedback.objects.filter(author=request.user).select_related("replied_by")
    return render(request, "accounts/my_feedback.html", {"notes": notes})


@login_required
def feedback_file(request, pk):
    """Release 1.6: a remark's file, as a download: for admins and the person who sent it."""
    note = get_object_or_404(Feedback.visible_to(request.user), pk=pk)
    if not note.file:
        raise Http404(_("This remark has no file."))
    try:
        file = note.file.open("rb")
    except OSError:
        raise Http404(_("This file is missing from the server."))
    return FileResponse(file, as_attachment=True, filename=note.filename)
