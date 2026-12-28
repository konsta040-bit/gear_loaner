"""Gear inventory models.

The club tracks individual physical units, not just quantities: a model
such as "Canon EOS R6" has units "Canon EOS R6 #1", "Canon EOS R6 #2", ...
Each unit is tagged EVENT GEAR or NON-EVENT GEAR and has its own status
and history. Bookings (a later step) will reference units, which is what
makes per-unit overlap checks and damage tracing possible.
"""

from django.conf import settings
from django.db import models
from django.utils import timezone


class Category(models.Model):
    """A gear category, e.g. "Lenses - primes" or "Lighting"."""

    name = models.CharField(max_length=100, unique=True)
    description = models.TextField(blank=True)

    class Meta:
        ordering = ["name"]
        verbose_name_plural = "categories"

    def __str__(self):
        return self.name


class GearModel(models.Model):
    """A gear model, e.g. "Canon EOS R6 + EF-RF adapter".

    The same model can have units in both tags (Canon 6D: two event units
    and two non-event units) — the tag lives on the unit, not the model.
    """

    name = models.CharField(max_length=200)
    category = models.ForeignKey(
        Category,
        on_delete=models.PROTECT,
        related_name="models",
    )
    description = models.TextField(blank=True)

    class Meta:
        ordering = ["category__name", "name"]
        constraints = [
            models.UniqueConstraint(
                fields=["category", "name"],
                name="unique_model_name_per_category",
            )
        ]

    def __str__(self):
        return self.name

    @property
    def unit_count(self):
        return self.units.count()

    @property
    def loanable_count(self):
        return self.units.loanable().count()

    @property
    def event_loanable_count(self):
        return self.units.loanable().event_gear().count()


class GearUnitQuerySet(models.QuerySet):
    def loanable(self):
        """Units that can be booked right now (ignoring existing bookings)."""
        return self.filter(status=GearUnit.Status.LOANABLE)

    def event_gear(self):
        return self.filter(tag=GearUnit.Tag.EVENT)

    def non_event_gear(self):
        return self.filter(tag=GearUnit.Tag.NON_EVENT)


class GearUnit(models.Model):
    """One physical, individually numbered piece of gear."""

    class Tag(models.TextChoices):
        EVENT = "event", "EVENT GEAR"
        NON_EVENT = "non_event", "NON-EVENT GEAR"

    class Status(models.TextChoices):
        LOANABLE = "loanable", "Loanable"
        NOT_LOANABLE = "not_loanable", "Not loanable"
        OUT_OF_SERVICE = "out_of_service", "Out of service"
        RETIRED = "retired", "Retired"

    model = models.ForeignKey(
        GearModel,
        on_delete=models.CASCADE,
        related_name="units",
    )
    unit_number = models.PositiveIntegerField(
        help_text="Number on the physical label, e.g. 2 for 'R6 body #2'."
    )
    tag = models.CharField(max_length=20, choices=Tag.choices)
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.LOANABLE,
    )
    label = models.CharField(
        max_length=120,
        blank=True,
        help_text="Optional display name. Blank uses 'Model #number'.",
    )
    serial_number = models.CharField(max_length=100, blank=True)
    condition_notes = models.TextField(blank=True)
    location = models.CharField(
        max_length=120,
        blank=True,
        help_text="Where the unit is normally stored.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = GearUnitQuerySet.as_manager()

    class Meta:
        ordering = ["model__category__name", "model__name", "unit_number"]
        constraints = [
            models.UniqueConstraint(
                fields=["model", "unit_number"],
                name="unique_unit_number_per_model",
            )
        ]
        indexes = [
            models.Index(fields=["tag", "status"]),
        ]

    def __str__(self):
        return self.display_label

    @property
    def display_label(self):
        if self.label:
            return self.label
        return f"{self.model.name} #{self.unit_number}"

    @property
    def is_event_gear(self):
        return self.tag == self.Tag.EVENT

    @property
    def is_loanable(self):
        return self.status == self.Status.LOANABLE


class ConditionReport(models.Model):
    """A note about a unit's condition, kept in the unit's history.

    Created by admins and (in the pickup step) by the borrower checking
    gear out. Reports are never deleted with a booking — they are the
    evidence trail for when damage appeared.
    """

    class Severity(models.TextChoices):
        INFO = "info", "Info"
        MINOR = "minor", "Minor"
        MAJOR = "major", "Major"
        OUT_OF_SERVICE = "out_of_service", "Out of service"

    unit = models.ForeignKey(
        GearUnit,
        on_delete=models.CASCADE,
        related_name="condition_reports",
    )
    title = models.CharField(max_length=200)
    details = models.TextField(blank=True)
    severity = models.CharField(
        max_length=20,
        choices=Severity.choices,
        default=Severity.MINOR,
    )
    reported_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="reported_condition_reports",
    )
    reported_at = models.DateTimeField(auto_now_add=True)
    resolved = models.BooleanField(default=False)
    resolved_at = models.DateTimeField(null=True, blank=True)
    resolved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="resolved_condition_reports",
    )

    class Meta:
        ordering = ["-reported_at"]

    def __str__(self):
        return f"{self.title} ({self.unit})"

    def save(self, *args, **kwargs):
        if self.resolved and self.resolved_at is None:
            self.resolved_at = timezone.now()
        elif not self.resolved:
            self.resolved_at = None
        super().save(*args, **kwargs)
