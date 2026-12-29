from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.views import LoginView
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.decorators import method_decorator
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_http_methods

from .forms import (
    MemberAuthenticationForm,
    MemberRegistrationForm,
    PasswordResetForm,
    TermsAcceptanceForm,
    invite_form_for_profile,
)
from .models import AccessToken, MemberProfile
from .services import get_member_profile, member_can_log_in, register_self_service_member


@method_decorator(ensure_csrf_cookie, name="dispatch")
class MemberLoginView(LoginView):
    """Always set the CSRF cookie on GET so the login form token matches."""

    template_name = "members/login.html"
    authentication_form = MemberAuthenticationForm

    def get_success_url(self):
        next_url = super().get_success_url()
        profile = get_member_profile(self.request.user)
        if profile is not None and not profile.terms_accepted:
            terms_url = reverse("members:accept_terms")
            if next_url:
                return f"{terms_url}?{urlencode({'next': next_url})}"
            return terms_url
        return next_url


def _get_valid_token(token, purpose):
    access = get_object_or_404(
        AccessToken.objects.select_related("user", "user__member_profile"),
        token=token,
        purpose=purpose,
    )
    if not access.is_valid:
        return None, access
    return access, access


@ensure_csrf_cookie
@require_http_methods(["GET", "POST"])
def accept_invite(request, token):
    access, token_row = _get_valid_token(token, AccessToken.Purpose.INVITE)
    if access is None:
        return render(
            request,
            "members/token_invalid.html",
            {"purpose": "invite"},
            status=410,
        )

    profile = token_row.user.member_profile
    needs_terms = not profile.terms_accepted

    if request.method == "POST":
        form = invite_form_for_profile(
            token_row.user, request.POST, needs_terms=needs_terms
        )
        if form.is_valid():
            form.save()
            if needs_terms:
                profile.record_terms_acceptance()
            token_row.mark_used()
            login(request, token_row.user)
            messages.success(request, "Welcome — you are now signed in.")
            return redirect("home")
    else:
        form = invite_form_for_profile(
            token_row.user, needs_terms=needs_terms
        )

    return render(
        request,
        "members/accept_invite.html",
        {"form": form, "profile": profile, "needs_terms": needs_terms},
    )


@ensure_csrf_cookie
@require_http_methods(["GET", "POST"])
def password_reset(request, token):
    access, token_row = _get_valid_token(token, AccessToken.Purpose.PASSWORD_RESET)
    if access is None:
        return render(
            request,
            "members/token_invalid.html",
            {"purpose": "reset"},
            status=410,
        )

    if request.method == "POST":
        form = PasswordResetForm(token_row.user, request.POST)
        if form.is_valid():
            form.save()
            token_row.mark_used()
            messages.success(
                request, "Password updated. You can sign in with the new password."
            )
            return redirect("members:login")
    else:
        form = PasswordResetForm(token_row.user)

    return render(request, "members/password_reset.html", {"form": form})


@ensure_csrf_cookie
@require_http_methods(["GET", "POST"])
def register(request):
    if request.user.is_authenticated and member_can_log_in(request.user):
        return redirect("home")

    if request.method == "POST":
        form = MemberRegistrationForm(request.POST)
        if form.is_valid():
            register_self_service_member(form)
            return redirect("members:register_done")
    else:
        form = MemberRegistrationForm()

    return render(request, "members/register.html", {"form": form})


@require_http_methods(["GET"])
def register_done(request):
    return render(request, "members/register_done.html")


@ensure_csrf_cookie
@require_http_methods(["GET", "POST"])
def accept_terms(request):
    if not request.user.is_authenticated:
        return redirect("members:login")
    try:
        profile = request.user.member_profile
    except MemberProfile.DoesNotExist:
        messages.error(request, "No member profile is linked to this account.")
        return redirect("home")

    next_url = request.POST.get("next") or request.GET.get("next") or ""
    if next_url and not url_has_allowed_host_and_scheme(
        next_url, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        next_url = ""

    if profile.terms_accepted:
        return redirect(next_url or "home")

    if request.method == "POST":
        form = TermsAcceptanceForm(request.POST)
        if form.is_valid():
            profile.record_terms_acceptance()
            messages.success(request, "Thank you — loan terms accepted.")
            return redirect(next_url or "home")
    else:
        form = TermsAcceptanceForm()

    return render(
        request,
        "members/accept_terms.html",
        {"form": form, "next_url": next_url},
    )