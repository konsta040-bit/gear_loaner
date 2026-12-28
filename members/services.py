"""Member access helpers shared by views, admin and (later) the Telegram bot."""

from django.contrib.auth import get_user_model
from django.urls import reverse

from .models import AccessToken, MemberProfile

User = get_user_model()


class MemberAccessError(Exception):
    """Raised when a member fails a login or booking permission check."""


def get_member_profile(user):
    if user is None or not user.is_authenticated:
        return None
    try:
        return user.member_profile
    except MemberProfile.DoesNotExist:
        return None


def member_can_log_in(user):
    profile = get_member_profile(user)
    return profile is not None and profile.can_log_in()


def require_member_login(user):
    profile = get_member_profile(user)
    if profile is None:
        raise MemberAccessError("No member profile is linked to this account.")
    if not profile.is_active_member:
        raise MemberAccessError("This member account has been deactivated.")
    if not profile.is_member:
        raise MemberAccessError("Club membership has not been confirmed yet.")
    if not profile.terms_accepted:
        raise MemberAccessError("Loan terms have not been accepted.")
    if not user.is_active:
        raise MemberAccessError("This login has been disabled.")
    return profile


def member_can_book(user):
    """Any logged-in member with booking access may book individual gear."""
    return require_member_login(user)


def member_can_book_event_gear(user):
    profile = require_member_login(user)
    if not profile.can_book_event_gear:
        raise MemberAccessError(
            "You do not have permission to book EVENT GEAR as a group."
        )
    return profile


def member_can_book_all_gear(user):
    profile = require_member_login(user)
    if not profile.can_book_all_gear:
        raise MemberAccessError(
            "You do not have permission to book ALL GEAR as a group."
        )
    return profile


def build_access_url(request, access_token):
    """Absolute URL for an invite or password-reset link."""
    if access_token.purpose == AccessToken.Purpose.INVITE:
        path_name = "members:invite"
    else:
        path_name = "members:password_reset"
    path = reverse(path_name, kwargs={"token": access_token.token})
    return request.build_absolute_uri(path)