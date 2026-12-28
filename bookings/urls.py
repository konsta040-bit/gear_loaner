from django.urls import path

from . import views

app_name = "bookings"

urlpatterns = [
    path("", views.booking_list, name="list"),
    path("new/", views.booking_start, name="start"),
    path("new/availability/", views.booking_availability, name="availability"),
    path(
        "new/individual/",
        views.booking_create_individual,
        name="create_individual",
    ),
    path(
        "new/group/<str:kind>/",
        views.booking_create_group,
        name="create_group",
    ),
    path("<int:pk>/", views.booking_detail, name="detail"),
    path("<int:pk>/edit/", views.booking_edit, name="edit"),
    path("<int:pk>/cancel/", views.booking_cancel_view, name="cancel"),
    path("summary/", views.booking_summary, name="summary"),
    path("summary/print/", views.booking_summary_print, name="summary_print"),
    path("summary/export.csv", views.booking_summary_csv, name="summary_csv"),
    path(
        "units/<int:unit_id>/history/",
        views.unit_history,
        name="unit_history",
    ),
]