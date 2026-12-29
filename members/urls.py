from django.contrib.auth.views import LogoutView
from django.urls import path

from .middleware import access_denied
from .views import (
    MemberLoginView,
    accept_invite,
    accept_terms,
    password_reset,
    register,
    register_done,
)

app_name = "members"

urlpatterns = [
    path("register/", register, name="register"),
    path("register/done/", register_done, name="register_done"),
    path("login/", MemberLoginView.as_view(), name="login"),
    path("logout/", LogoutView.as_view(next_page="home"), name="logout"),
    path("invite/<str:token>/", accept_invite, name="invite"),
    path("reset/<str:token>/", password_reset, name="password_reset"),
    path("terms/", accept_terms, name="accept_terms"),
    path("access-denied/", access_denied, name="access_denied"),
]