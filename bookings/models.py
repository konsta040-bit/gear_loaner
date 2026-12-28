"""Booking models with per-unit overlap protection.

Each BookingLine stores a copy of the booking window so PostgreSQL can enforce
``no overlapping active lines for the same gear unit`` via an EXCLUDE
constraint (see migration ``0002_booking_overlap_exclusion``). Application code
in ``bookings.services`` mirrors the same rules on SQLite and before insert.
"""

from django.conf import settings
from django.contrib.postgres.constraints import ExclusionConstraint
from django.contrib.postgres.fields import RangeOperators
from django.db import models
from django.db.models import F, Func, Q


def tstzrange_half_open():
    """Half-open [pickup, return) range used by the overlap EXCLUDE constraint."""

    return Func(
        F("pickup_at"),
        F("return_at"),
        function="tstzrange",
        template="tstzrange(%(expressions)s, '[)')",
    )


class Booking(models.Model):
    """A reservation — individual gear, EVENT GEAR group, or ALL GEAR group."""

    class Kind(models.TextChoices):
        INDIVIDUAL = "individual", "Individual items"
        EVENT_GEAR = "event_gear", "EVENT GEAR"
        ALL_GEAR = "all_gear", "ALL GEAR"

    class Status(models.TextChoices):
        ACTIVE = "active", "Active"
        CANCELLED = "cancelled", "Cancelled"

    member = models.ForeignKey(
        "members.MemberProfile",
        on_delete=models.PROTECT,
        related_name="bookings",
    )
    booked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="bookings_created",
    )
    kind = models.CharField(max_length=20, choices=Kind.choices)
    pickup_at = models.DateTimeField()
    return_at = models.DateTimeField()
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.ACTIVE,
    )
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-pickup_at", "-created_at"]
        indexes = [
            models.Index(fields=["status", "pickup_at", "return_at"]),
            models.Index(fields=["kind", "status", "pickup_at"]),
        ]

    def __str__(self):
        return (
            f"{self.member} — {self.get_kind_display()} "
            f"({self.pickup_at:%Y-%m-%d %H:%M} → {self.return_at:%Y-%m-%d %H:%M})"
        )

    @property
    def is_active(self):
        return self.status == self.Status.ACTIVE

    @property
    def has_collected_units(self):
        return self.lines.filter(picked_up_at__isnull=False).exists()


class BookingLine(models.Model):
    """One physical unit on a booking, with denormalised window for overlap checks."""

    booking = models.ForeignKey(
        Booking,
        on_delete=models.CASCADE,
        related_name="lines",
    )
    gear_unit = models.ForeignKey(
        "gear.GearUnit",
        on_delete=models.PROTECT,
        related_name="booking_lines",
    )
    pickup_at = models.DateTimeField()
    return_at = models.DateTimeField()
    counts_for_overlap = models.BooleanField(
        default=True,
        help_text="False when the parent booking is cancelled.",
    )
    picked_up_at = models.DateTimeField(null=True, blank=True)
    picked_up_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="pickups_confirmed",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["gear_unit__model__name", "gear_unit__unit_number"]
        constraints = [
            models.UniqueConstraint(
                fields=["booking", "gear_unit"],
                name="unique_unit_per_booking",
            ),
            ExclusionConstraint(
                name="exclude_overlapping_active_unit_bookings",
                expressions=[
                    (F("gear_unit"), RangeOperators.EQUAL),
                    (tstzrange_half_open(), RangeOperators.OVERLAPS),
                ],
                condition=Q(counts_for_overlap=True),
                violation_error_message=(
                    "This gear unit already has an overlapping booking for these times."
                ),
            ),
        ]
        indexes = [
            models.Index(fields=["gear_unit", "pickup_at", "return_at"]),
            models.Index(fields=["counts_for_overlap", "pickup_at", "return_at"]),
        ]

    def __str__(self):
        return f"{self.gear_unit} on {self.booking}"

    @property
    def is_picked_up(self):
        return self.picked_up_at is not None

    @property
    def pickup_status_label(self):
        if self.is_picked_up:
            return "Picked up"
        return "Booked (not collected)"

    def save(self, *args, **kwargs):
        from django.db import connection

        from .services import active_lines_overlapping

        if self.counts_for_overlap and connection.vendor != "postgresql":
            conflict = (
                active_lines_overlapping(
                    self.gear_unit,
                    self.pickup_at,
                    self.return_at,
                    exclude_line_ids=[self.pk] if self.pk else None,
                )
                .order_by("pk")
                .first()
            )
            if conflict is not None:
                from django.core.exceptions import ValidationError

                raise ValidationError(
                    "This gear unit already has an overlapping booking for these times."
                )
        super().save(*args, **kwargs)