from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import AuthenticationForm, SetPasswordForm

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
            "Your account is not ready for booking yet. A board member must "
            "confirm membership; you must also accept the loan terms."
        ),
    }

    def confirm_login_allowed(self, user):
        super().confirm_login_allowed(user)
        from .services import member_can_log_in

        if not member_can_log_in(user):
            raise forms.ValidationError(
                self.error_messages["invalid_member"],
                code="invalid_member",
            )


class AcceptInviteForm(SetPasswordForm):
    """Set a password when opening an invite link."""

    accept_terms = forms.BooleanField(
        required=True,
        label=TERMS_LABEL,
    )


class PasswordResetForm(SetPasswordForm):
    """Set a new password from an admin-generated reset link."""

    pass


class TermsAcceptanceForm(forms.Form):
    accept_terms = forms.BooleanField(required=True, label=TERMS_LABEL)