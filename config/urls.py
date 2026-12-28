"""URL routing for the gear booking project."""

from django.contrib import admin
from django.http import JsonResponse
from django.urls import include, path
from django.views.generic import TemplateView


def healthcheck(request):
    """Tiny endpoint for uptime checks; does not touch the database."""
    return JsonResponse({"status": "ok"})


admin.site.site_header = "TT-kamerat gear admin"
admin.site.site_title = "TTK gear"
admin.site.index_title = "Gear booking administration"

urlpatterns = [
    path(
        "",
        TemplateView.as_view(template_name="home.html"),
        name="home",
    ),
    path("health/", healthcheck, name="healthcheck"),
    path("members/", include("members.urls")),
    path("bookings/", include("bookings.urls")),
    path("admin/", admin.site.urls),
]
