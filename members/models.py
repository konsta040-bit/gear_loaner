"""Club member profile and one-time access tokens.

Members log in with Django's built-in auth (username + password). They may
self-register on the site or use admin-sent invite links. New accounts stay
``is_member=False`` until an admin confirms club membership.
"""

import secrets

from django.conf import settings
from django.db import models
from django.utils import timezone


class PendingMemberProfileManager(models.Manager):
    def get_queryset(self):
        return super().get_queryset().filter(is_member=False)


class MemberProfile(models.Model):
    """Extra fields for a club member, one-to-one with Django's User."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="member_profile",
    )
    display_name = models.CharField(
        max_length=120,
        help_text="How the member's name appears in booking lists.",
    )
    telegram_handle = models.CharField(
        max_length=80,
        blank=True,
        help_text="Optional @handle for finding them in Telegram.",
    )
    contact_email = models.EmailField(
        blank=True,
        help_text="Optional contact address; not used for login or mail.",
    )
    is_member = models.BooleanField(
        default=False,
        help_text="Board has confirmed club membership.",
    )
    terms_accepted_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When the member accepted the loan terms (admin or member).",
    )
    can_book_event_gear = models.BooleanField(
        default=False,
        help_text="May create EVENT GEAR group bookings.",
    )
    can_book_all_gear = models.BooleanField(
        default=False,
        help_text="May create ALL GEAR group bookings.",
    )
    is_active_member = models.BooleanField(
        default=True,
        help_text="Uncheck to end access immediately.",
    )
    notes = models.TextField(blank=True, help_text="Admin-only notes.")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["display_name", "user__username"]

    def __str__(self):
        return self.display_name

    @property
    def terms_accepted(self):
        return self.terms_accepted_at is not None

    @property
    def booking_list_label(self):
        """How other members see who holds a booking (Telegram handle preferred)."""
        handle = (self.telegram_handle or "").strip()
        if handle:
            return handle if handle.startswith("@") else f"@{handle}"
        return self.display_name

    def can_log_in(self):
        """Whether this member may authenticate and use the booking app."""
        return (
            self.is_active_member
            and self.is_member
            and self.terms_accepted
            and self.user.is_active
        )

    def record_terms_acceptance(self, when=None):
        if self.terms_accepted_at is None:
            self.terms_accepted_at = when or timezone.now()
            self.save(update_fields=["terms_accepted_at", "updated_at"])


class PendingMemberProfile(MemberProfile):
    """Profiles waiting for board membership confirmation (``is_member``)."""

    objects = PendingMemberProfileManager()

    class Meta:
        proxy = True
        verbose_name = "pending approval"
        verbose_name_plural = "pending approval"


class AccessToken(models.Model):
    """One-time invite or password-reset link."""

    class Purpose(models.TextChoices):
        INVITE = "invite", "Invite / set password"
        PASSWORD_RESET = "reset", "Password reset"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="access_tokens",
    )
    purpose = models.CharField(max_length=10, choices=Purpose.choices)
    token = models.CharField(max_length=64, unique=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_access_tokens",
    )

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["token"]),
            models.Index(fields=["user", "purpose", "used_at"]),
        ]

    def __str__(self):
        state = "used" if self.used_at else "open"
        return f"{self.get_purpose_display()} for {self.user} ({state})"

    @classmethod
    def create_for_user(cls, *, user, purpose, created_by=None, valid_days=14):
        now = timezone.now()
        return cls.objects.create(
            user=user,
            purpose=purpose,
            token=secrets.token_urlsafe(32),
            expires_at=now + timezone.timedelta(days=valid_days),
            created_by=created_by,
        )

    @property
    def is_valid(self):
        if self.used_at is not None:
            return False
        return timezone.now() < self.expires_at

    def mark_used(self):
        self.used_at = timezone.now()
        self.save(update_fields=["used_at"])