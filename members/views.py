from django.contrib import messages
from django.contrib.auth import login
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods

from .forms import AcceptInviteForm, PasswordResetForm, TermsAcceptanceForm
from .models import AccessToken, MemberProfile


def _get_valid_token(token, purpose):
    access = get_object_or_404(
        AccessToken.objects.select_related("user", "user__member_profile"),
        token=token,
        purpose=purpose,
    )
    if not access.is_valid:
        return None, access
    return access, access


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
        form = AcceptInviteForm(token_row.user, request.POST)
        if needs_terms and not request.POST.get("accept_terms"):
            form.add_error("accept_terms", "You must accept the loan terms.")
        if form.is_valid():
            form.save()
            if needs_terms:
                profile.record_terms_acceptance()
            token_row.mark_used()
            login(request, token_row.user)
            messages.success(request, "Welcome — you are now signed in.")
            return redirect("home")
    else:
        form = AcceptInviteForm(token_row.user)
        if not needs_terms:
            form.fields.pop("accept_terms")

    return render(
        request,
        "members/accept_invite.html",
        {"form": form, "profile": profile, "needs_terms": needs_terms},
    )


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


@require_http_methods(["GET", "POST"])
def accept_terms(request):
    if not request.user.is_authenticated:
        return redirect("members:login")
    try:
        profile = request.user.member_profile
    except MemberProfile.DoesNotExist:
        messages.error(request, "No member profile is linked to this account.")
        return redirect("home")

    if profile.terms_accepted:
        return redirect("home")

    if request.method == "POST":
        form = TermsAcceptanceForm(request.POST)
        if form.is_valid():
            profile.record_terms_acceptance()
            messages.success(request, "Thank you — loan terms accepted.")
            return redirect("home")
    else:
        form = TermsAcceptanceForm()

    return render(request, "members/accept_terms.html", {"form": form})