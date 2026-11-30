import logging

from django import forms
from django.conf import settings
from django.contrib.auth.forms import (
    AuthenticationForm,
    PasswordChangeForm,
    PasswordResetForm,
    SetPasswordForm,
    UserChangeForm,
)
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils.translation import get_language, gettext
from django.utils.translation import gettext_lazy as _

from projects.forms import BootstrapFormMixin

from .models import NO_ADMIN_LEFT, Feedback, User, leaves_no_active_admin, role_change_error
from .pictures import MAX_PICTURE_MB, make_profile_picture

logger = logging.getLogger(__name__)


def picture_help_text():
    """The hint under the picture boxes, in the language of the page."""
    return gettext("A JPG or PNG picture, up to %(size)s MB. It is cut to a square.") % {"size": MAX_PICTURE_MB}


class PictureFormMixin:
    """For forms with a "picture" field: the uploaded picture is replaced by a small square JPEG
    (see pictures.py), and a "remove_picture" tick box (when the form has one) removes it."""

    def clean_picture(self):
        picture = self.cleaned_data.get("picture")
        if picture and picture != self.initial.get("picture"):  # a new file was uploaded
            return make_profile_picture(picture)
        return picture

    def save(self, commit=True):
        if self.cleaned_data.get("remove_picture") and not self.files.get("picture"):
            self.instance.picture = ""  # no picture (the old file is deleted, see User.save)
        return super().save(commit)


class ProfileForm(PictureFormMixin, BootstrapFormMixin, forms.ModelForm):
    """What people change in their own profile. Names and email are changed by an admin."""

    picture = forms.ImageField(
        label=_("Picture"),
        required=False,
        widget=forms.FileInput(attrs={"accept": "image/jpeg,image/png,image/webp,image/gif"}),
    )
    remove_picture = forms.BooleanField(required=False, label=_("Remove my picture"))
    language = forms.ChoiceField(
        label=_("Language"),
        choices=settings.LANGUAGES,
        required=False,  # a form sent without it (an old page, a script) keeps the language as it is
        help_text=_("The language of your pages and of the emails you get."),
    )

    class Meta:
        model = User
        fields = ["phone", "picture", "language"]
        labels = {"phone": _("Phone number")}
        # dir="ltr": a phone number reads from left to right, even in Arabic
        widgets = {
            "phone": forms.TextInput(attrs={"placeholder": "+222 22 12 34 56", "autocomplete": "tel", "dir": "ltr"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["picture"].help_text = picture_help_text()
        if not self.instance.language:
            # Not chosen yet: the language of this page
            self.initial["language"] = get_language()

    def clean_language(self):
        return self.cleaned_data["language"] or self.instance.language


class StyledPasswordChangeForm(BootstrapFormMixin, PasswordChangeForm):
    """Django's "change your password" form, with the app's look. Whoever uses it chooses their own
    password, so a temporary password stops being temporary."""

    def clean(self):
        cleaned_data = super().clean()
        old_password = cleaned_data.get("old_password")
        new_password = cleaned_data.get("new_password1")
        if self.user.must_change_password and old_password and new_password == old_password:
            self.add_error("new_password1", ValidationError(
                _("Choose a password that is different from the temporary one."), code="same_password"))
        return cleaned_data

    def save(self, commit=True):
        self.user.mark_password_as_own()
        return super().save(commit)


# One reset email per account every two minutes: the form can't be used to flood someone's inbox
RESET_EMAIL_PAUSE_SECONDS = 120


class StyledPasswordResetForm(BootstrapFormMixin, PasswordResetForm):
    """"Forgot my password": the work email address. The email is sent in the language of the person's
    profile, with a link that starts with SITE_URL (not with the address the browser used)."""

    email = forms.EmailField(label=_("Work email address"), max_length=254, widget=forms.EmailInput(
        attrs={"autocomplete": "email", "dir": "ltr", "autofocus": True}))

    def send_mail(self, subject_template_name, email_template_name, context, from_email, to_email,
                  html_email_template_name=None):
        from projects.emails import (
            email_password_reset,  # here, because projects imports accounts
        )

        person = context["user"]
        if not cache.add(f"password-reset-email-{person.pk}", 1, RESET_EMAIL_PAUSE_SECONDS):
            return  # one was just sent
        link = settings.SITE_URL.rstrip("/") + reverse(
            "password_reset_confirm", kwargs={"uidb64": context["uid"], "token": context["token"]})
        try:
            email_password_reset(person, link)
        except Exception:  # the page answers the same whatever happens, so nobody can probe for accounts
            logger.exception("Couldn't send the password reset email to %s", to_email)


class StyledSetPasswordForm(BootstrapFormMixin, SetPasswordForm):
    """Choosing a new password from the email link. It is the person's own choice, so a temporary
    password stops being temporary."""

    def save(self, commit=True):
        self.user.mark_password_as_own()
        return super().save(commit)


class LoginForm(AuthenticationForm):
    """The login page: the work email address (or the username) and the password (Stage 18a)."""

    error_messages = {
        **AuthenticationForm.error_messages,
        "invalid_login": _(
            "Please enter a correct work email address (or username) and password. "
            "Note that the password is case-sensitive."
        ),
        "expired": _("Your temporary password has expired. Ask an admin for a new one."),
    }

    def confirm_login_allowed(self, user):
        super().confirm_login_allowed(user)
        # The password is right, but a temporary one is only valid for a few days
        if user.temporary_password_expired:
            raise ValidationError(self.error_messages["expired"], code="expired")


class UserAdminChangeForm(PictureFormMixin, UserChangeForm):
    """The person's page in Django's admin panel: a new picture is made small and square too,
    and the last active admin can't lose the Admin role or be deactivated there."""

    def clean(self):
        cleaned_data = super().clean()
        # A superuser is always an admin (see User.save)
        superuser = cleaned_data.get("is_superuser", self.instance.is_superuser)
        role = User.Role.ADMIN if superuser else cleaned_data.get("role", self.instance.role)
        is_active = cleaned_data.get("is_active", self.instance.is_active)
        if leaves_no_active_admin(self.instance, role, is_active):
            raise forms.ValidationError(NO_ADMIN_LEFT)
        refused = role_change_error(self.instance, cleaned_data.get("role", self.instance.role), superuser)
        if refused:
            raise forms.ValidationError(refused)
        return cleaned_data


class FeedbackForm(BootstrapFormMixin, forms.ModelForm):
    """"Give feedback": the rating (the stars are drawn by the page), the kind of remark, a message."""

    anonymous = forms.BooleanField(required=False, label=_("Send without my name"),
                                   help_text=_("Admins will read your feedback, but they won't see who sent it."))

    class Meta:
        model = Feedback
        fields = ["rating", "kind", "message", "file", "page"]
        labels = {"kind": _("What is it about?"), "message": _("Your message (optional)"),
                  "file": _("A screenshot or a file (optional)")}
        widgets = {
            "rating": forms.RadioSelect,
            "message": forms.Textarea(attrs={"rows": 5, "maxlength": Feedback.MAX_MESSAGE}),
            "page": forms.HiddenInput,
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["rating"].choices = Feedback.RATINGS  # without the empty choice
        self.fields["rating"].error_messages["required"] = _("Choose a rating from 1 to 5 stars.")
        self.fields["page"].required = False

    def clean_page(self):
        """Only an address of this site (starting with one "/") is kept: it only tells where the person was."""
        page = self.cleaned_data.get("page", "")
        return page if page.startswith("/") and not page.startswith("//") else ""

    def clean_message(self):
        return self.cleaned_data.get("message", "").strip()

    def clean_file(self):
        from projects.forms import check_file  # release 1.6: the rule of every uploaded file

        return check_file(self.cleaned_data.get("file"))


class FeedbackReplyForm(BootstrapFormMixin, forms.Form):
    """Release 1.6: an admin's reply to a remark; the author reads it under "My feedback"."""

    reply = forms.CharField(label=_("Reply"), widget=forms.Textarea(attrs={"rows": 3}),
                            error_messages={"required": _("Write the reply first.")})

    def clean_reply(self):
        reply = self.cleaned_data["reply"].strip()
        if not reply:
            raise forms.ValidationError(_("Write the reply first."))
        return reply


class NotificationPreferencesForm(BootstrapFormMixin, forms.ModelForm):
    """Which emails I want (My profile). The bell always shows everything, and the emails about the security
    of the account (forgot password, password changed) are always sent."""

    class Meta:
        model = User
        fields = ["email_assigned", "email_unblocked", "email_project", "email_reminder"]
        labels = {
            # Release 1.6: the approval emails follow this choice too (asked, approved, sent back)
            "email_assigned": _("A task is given to me, or an approval concerns me"),
            "email_unblocked": _("A task I was waiting for is done"),
            "email_project": _("My place in a project changes (team, manager role)"),
            "email_reminder": _("The daily reminder of my late tasks and the ones due soon"),
        }
