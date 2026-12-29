from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from members.forms import MemberAuthenticationForm
from members.models import AccessToken, MemberProfile
from members.services import (
    member_can_book_all_gear,
    member_can_book_event_gear,
    member_can_log_in,
)

User = get_user_model()


class MemberFactory:
    @staticmethod
    def create(
        username="member1",
        *,
        is_member=True,
        terms=True,
        active=True,
        event_gear=False,
        all_gear=False,
        password="test-pass-123",
    ):
        user = User.objects.create_user(username=username, password=password)
        profile = MemberProfile.objects.create(
            user=user,
            display_name=username.title(),
            is_member=is_member,
            terms_accepted_at=timezone.now() if terms else None,
            is_active_member=active,
            can_book_event_gear=event_gear,
            can_book_all_gear=all_gear,
        )
        return user, profile


class MemberAccessTests(TestCase):
    def test_can_log_in_requires_membership_terms_and_active(self):
        user, profile = MemberFactory.create()
        self.assertTrue(member_can_log_in(user))

        profile.is_member = False
        profile.save()
        self.assertFalse(member_can_log_in(user))

        profile.is_member = True
        profile.terms_accepted_at = None
        profile.save()
        self.assertFalse(member_can_log_in(user))

    def test_booking_permissions(self):
        user, profile = MemberFactory.create()
        with self.assertRaises(Exception):
            member_can_book_event_gear(user)
        with self.assertRaises(Exception):
            member_can_book_all_gear(user)

        profile.can_book_event_gear = True
        profile.can_book_all_gear = True
        profile.save()
        member_can_book_event_gear(user)
        member_can_book_all_gear(user)

    def test_login_form_rejects_non_member(self):
        user, _ = MemberFactory.create(is_member=False)
        form = MemberAuthenticationForm(
            data={"username": user.username, "password": "test-pass-123"}
        )
        self.assertFalse(form.is_valid())

    def test_first_login_prompts_terms_popup_with_link(self):
        user, profile = MemberFactory.create(username="firstlogin", terms=False)
        client = Client()
        response = client.post(
            reverse("members:login"),
            {"username": user.username, "password": "test-pass-123"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.url.startswith(reverse("members:accept_terms")))

        terms_page = client.get(response.url)
        self.assertEqual(terms_page.status_code, 200)
        body = terms_page.content.decode()
        self.assertIn("https://www.ttkamerat.fi/lainaustoiminta/", body)

        accept = client.post(response.url, {"accept_terms": "on"})
        self.assertEqual(accept.status_code, 302)
        profile.refresh_from_db()
        self.assertIsNotNone(profile.terms_accepted_at)

    def test_blocked_users_see_access_denied_page(self):
        deactivated, _ = MemberFactory.create(username="inactive", active=False)
        unconfirmed, _ = MemberFactory.create(
            username="unconfirmed", is_member=False
        )
        no_profile = User.objects.create_user(username="noprofile")
        for user in (deactivated, unconfirmed, no_profile):
            with self.subTest(user=user.username):
                client = Client()
                client.force_login(user)
                response = client.get(reverse("bookings:list"))
                # Fetches the target too, so a redirect loop fails here.
                self.assertRedirects(
                    response,
                    reverse("members:access_denied"),
                    target_status_code=403,
                )


class SelfRegistrationTests(TestCase):
    def test_register_creates_pending_member(self):
        client = Client()
        response = client.post(
            reverse("members:register"),
            {
                "username": "newself",
                "password1": "Str0ng-pass!",
                "password2": "Str0ng-pass!",
                "display_name": "New Self",
                "telegram_handle": "@newself",
                "contact_email": "new@example.com",
                "accept_terms": "on",
            },
        )
        self.assertRedirects(response, reverse("members:register_done"))
        user = User.objects.get(username="newself")
        profile = user.member_profile
        self.assertFalse(profile.is_member)
        self.assertTrue(profile.terms_accepted)
        self.assertEqual(profile.display_name, "New Self")

    def test_pending_member_cannot_log_in_until_approved(self):
        client = Client()
        client.post(
            reverse("members:register"),
            {
                "username": "pending1",
                "password1": "Str0ng-pass!",
                "password2": "Str0ng-pass!",
                "display_name": "Pending One",
                "accept_terms": "on",
            },
        )
        login = client.post(
            reverse("members:login"),
            {"username": "pending1", "password": "Str0ng-pass!"},
        )
        self.assertEqual(login.status_code, 200)
        self.assertIn("membership", login.content.decode().lower())

        profile = User.objects.get(username="pending1").member_profile
        profile.is_member = True
        profile.save()
        self.assertTrue(client.login(username="pending1", password="Str0ng-pass!"))

    def test_register_page_is_public(self):
        response = Client().get(reverse("members:register"))
        self.assertEqual(response.status_code, 200)


class InviteFlowTests(TestCase):
    def test_invite_sets_password_terms_and_logs_in(self):
        user = User.objects.create_user(username="newbie")
        user.set_unusable_password()
        user.save()
        profile = MemberProfile.objects.create(
            user=user,
            display_name="New Member",
            is_member=True,
        )
        token = AccessToken.create_for_user(
            user=user, purpose=AccessToken.Purpose.INVITE
        )
        client = Client()
        url = reverse("members:invite", kwargs={"token": token.token})
        response = client.post(
            url,
            {
                "new_password1": "Str0ng-pass!",
                "new_password2": "Str0ng-pass!",
                "accept_terms": "on",
            },
        )
        self.assertEqual(response.status_code, 302)
        profile.refresh_from_db()
        self.assertIsNotNone(profile.terms_accepted_at)
        token.refresh_from_db()
        self.assertIsNotNone(token.used_at)
        self.assertTrue(
            client.login(username="newbie", password="Str0ng-pass!")
        )

    def test_invite_sets_password_when_terms_already_recorded(self):
        user = User.objects.create_user(username="board_set_terms")
        user.set_unusable_password()
        user.save()
        MemberProfile.objects.create(
            user=user,
            display_name="Board Set Terms",
            is_member=True,
            terms_accepted_at=timezone.now(),
        )
        token = AccessToken.create_for_user(
            user=user, purpose=AccessToken.Purpose.INVITE
        )
        client = Client()
        url = reverse("members:invite", kwargs={"token": token.token})
        response = client.post(
            url,
            {
                "new_password1": "Board-pass-9!",
                "new_password2": "Board-pass-9!",
            },
        )
        self.assertEqual(response.status_code, 302, response.content.decode())
        self.assertTrue(
            client.login(username="board_set_terms", password="Board-pass-9!")
        )

    def test_login_shows_member_access_message_not_password_hint(self):
        user, _ = MemberFactory.create(username="notready", is_member=False)
        response = Client().post(
            reverse("members:login"),
            {"username": user.username, "password": "test-pass-123"},
        )
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn("club membership", body.lower())
        self.assertNotIn("did not match", body.lower())

    def test_expired_invite_shows_message(self):
        user, _ = MemberFactory.create(username="expired")
        token = AccessToken.create_for_user(
            user=user, purpose=AccessToken.Purpose.INVITE, valid_days=-1
        )
        response = Client().get(
            reverse("members:invite", kwargs={"token": token.token})
        )
        self.assertEqual(response.status_code, 410)