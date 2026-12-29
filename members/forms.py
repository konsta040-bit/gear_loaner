from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import (
    AuthenticationForm,
    SetPasswordForm,
    UserCreationForm,
)

User = get_user_model()


TERMS_LABEL = (
    "I have read and accept the club gear loan terms. I understand I am "
    "responsible for the gear while it is booked in my name."
)


class MemberAuthenticationForm(AuthenticationForm):
    """Standard login form with clearer errors for members who lack access."""

    error_messages = {
        **AuthenticationForm.error_messages,
        "inactive": "This login is not active. Contact a board member.",
        "invalid_member": (
            "Your account does not have active club membership yet. "
            "If you just registered, a board member must approve you in "
            "the admin panel first."
        ),
    }

    def confirm_login_allowed(self, user):
        super().confirm_login_allowed(user)
        from .services import get_member_profile

        profile = get_member_profile(user)
        if profile is None or not profile.is_active_member or not profile.is_member:
            raise forms.ValidationError(
                self.error_messages["invalid_member"],
                code="invalid_member",
            )


class AcceptInviteForm(SetPasswordForm):
    """Set a password when opening an invite link."""

    accept_terms = forms.BooleanField(
        required=False,
        label=TERMS_LABEL,
    )


def invite_form_for_profile(user, data=None, *, needs_terms: bool):
    """Build invite form; terms checkbox only when the profile still needs it."""
    form = AcceptInviteForm(user, data)
    if needs_terms:
        form.fields["accept_terms"].required = True
    else:
        form.fields.pop("accept_terms")
    return form


class PasswordResetForm(SetPasswordForm):
    """Set a new password from an admin-generated reset link."""

    pass


class TermsAcceptanceForm(forms.Form):
    accept_terms = forms.BooleanField(required=True, label=TERMS_LABEL)


class MemberRegistrationForm(UserCreationForm):
    """Self-service signup; ``is_member`` stays false until an admin approves."""

    display_name = forms.CharField(
        max_length=120,
        label="Display name",
        help_text="How your name appears in booking lists.",
    )
    telegram_handle = forms.CharField(
        max_length=80,
        required=False,
        label="Telegram handle",
        help_text="Optional @handle so the board can reach you.",
    )
    contact_email = forms.EmailField(
        required=False,
        label="Contact email",
        help_text="Optional; not used for login or mail from this app.",
    )
    accept_terms = forms.BooleanField(required=True, label=TERMS_LABEL)

    class Meta(UserCreationForm.Meta):
        model = User
        fields = ("username",)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ("username", "password1", "password2"):
            if name in self.fields:
                self.fields[name].widget.attrs.setdefault("autocomplete", "off")

    def save(self, commit=True):
        user = super().save(commit=False)
        if commit:
            user.save()
        return user