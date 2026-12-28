from django.contrib.auth.views import LoginView, LogoutView
from django.urls import path

from .forms import MemberAuthenticationForm
from .middleware import access_denied
from .views import accept_invite, accept_terms, password_reset

app_name = "members"

urlpatterns = [
    path(
        "login/",
        LoginView.as_view(
            template_name="members/login.html",
            authentication_form=MemberAuthenticationForm,
        ),
        name="login",
    ),
    path("logout/", LogoutView.as_view(next_page="home"), name="logout"),
    path("invite/<str:token>/", accept_invite, name="invite"),
    path("reset/<str:token>/", password_reset, name="password_reset"),
    path("terms/", accept_terms, name="accept_terms"),
    path("access-denied/", access_denied, name="access_denied"),
]