from django.shortcuts import redirect
from django.urls import resolve, reverse

from .services import get_member_profile, member_can_log_in


class MemberAccessMiddleware:
    """Keep deactivated or incomplete member accounts out of the booking site.

    Staff admins (``is_staff``) may use ``/admin/`` without a member profile.
    Public pages, health checks, login and invite links stay open.
    """

    EXEMPT_NAMES = {
        "home",
        "healthcheck",
        "members:login",
        "members:logout",
        "members:register",
        "members:register_done",
        "members:invite",
        "members:password_reset",
        "members:accept_terms",
        "members:access_denied",
        "admin:index",
        "admin:login",
        "admin:logout",
    }

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.process_request(request)
        if response is not None:
            return response
        return self.get_response(request)

    def process_request(self, request):
        path = request.path
        if path.startswith("/static/") or path.startswith("/media/"):
            return None

        try:
            match = resolve(path)
            url_name = match.view_name
        except Exception:
            return None

        if url_name in self.EXEMPT_NAMES or url_name.startswith("admin:"):
            return None

        user = request.user
        if not user.is_authenticated:
            login_url = reverse("members:login")
            if path == login_url:
                return None
            return redirect(f"{login_url}?next={path}")

        if user.is_staff and (
            path.startswith("/admin/") or url_name == "home"
        ):
            return None

        profile = get_member_profile(user)
        if profile is None:
            return redirect("members:access_denied")

        if not profile.is_active_member or not profile.is_member:
            return redirect("members:access_denied")

        if not profile.terms_accepted:
            if url_name == "members:accept_terms":
                return None
            return redirect("members:accept_terms")

        if not member_can_log_in(user) and not user.is_staff:
            return redirect("members:access_denied")

        return None


def access_denied(request):
    from django.shortcuts import render

    return render(request, "members/access_denied.html", status=403)