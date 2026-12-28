"""Booking rules: availability, overlaps, group expansion and updates."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from gear.models import ConditionReport, GearUnit
from members.models import MemberProfile
from members.services import (
    member_can_book,
    member_can_book_all_gear,
    member_can_book_event_gear,
)

from .models import Booking, BookingLine

User = get_user_model()


class BookingError(Exception):
    """Base class for booking rule violations."""


class BookingOverlapError(BookingError):
    """A unit would have two overlapping active bookings."""

    def __init__(self, message="", details=()):
        super().__init__(message)
        self.details = list(details)


class BookingPermissionError(BookingError):
    """The member is not allowed to make this booking."""


@dataclass
class OverlapDetail:
    gear_unit: GearUnit
    conflicting_line: BookingLine

    @property
    def booked_by_name(self):
        return str(self.conflicting_line.booking.member)


def intervals_overlap(pickup_a, return_a, pickup_b, return_b) -> bool:
    """Half-open [pickup, return): back-to-back times do not overlap."""
    if pickup_a >= return_a or pickup_b >= return_b:
        return False
    return pickup_a < return_b and return_a > pickup_b


def validate_time_window(pickup_at, return_at):
    if pickup_at >= return_at:
        raise BookingError("Return time must be after pickup time.")


def loanable_units_for_kind(kind: str):
    qs = GearUnit.objects.loanable().select_related("model", "model__category")
    if kind == Booking.Kind.EVENT_GEAR:
        return qs.event_gear()
    if kind == Booking.Kind.ALL_GEAR:
        return qs
    return qs


def active_lines_overlapping(
    gear_unit,
    pickup_at,
    return_at,
    *,
    exclude_line_ids=None,
):
    """Booking lines that would conflict with the proposed window."""
    qs = BookingLine.objects.filter(
        gear_unit=gear_unit,
        counts_for_overlap=True,
        pickup_at__lt=return_at,
        return_at__gt=pickup_at,
    ).select_related(
        "booking",
        "booking__member",
        "gear_unit",
        "gear_unit__model",
    )
    if exclude_line_ids:
        qs = qs.exclude(pk__in=exclude_line_ids)
    return qs


def find_overlaps_for_units(
    units: Iterable[GearUnit],
    pickup_at,
    return_at,
    *,
    exclude_booking_id=None,
) -> list[OverlapDetail]:
    """First conflicting line per unit, fetched in one query for all units."""
    validate_time_window(pickup_at, return_at)
    units = list(units)
    lines = BookingLine.objects.filter(
        gear_unit_id__in=[unit.pk for unit in units],
        counts_for_overlap=True,
        pickup_at__lt=return_at,
        return_at__gt=pickup_at,
    )
    if exclude_booking_id is not None:
        lines = lines.exclude(booking_id=exclude_booking_id)
    first_conflict = {}
    for line in lines.select_related("booking__member").order_by("pickup_at"):
        first_conflict.setdefault(line.gear_unit_id, line)
    return [
        OverlapDetail(unit, first_conflict[unit.pk])
        for unit in units
        if unit.pk in first_conflict
    ]


def units_available_for_window(
    kind: str,
    pickup_at,
    return_at,
    *,
    exclude_booking_id=None,
) -> tuple[list[GearUnit], list[OverlapDetail]]:
    validate_time_window(pickup_at, return_at)
    units = list(loanable_units_for_kind(kind))
    overlaps = find_overlaps_for_units(
        units,
        pickup_at,
        return_at,
        exclude_booking_id=exclude_booking_id,
    )
    blocked = {detail.gear_unit.pk for detail in overlaps}
    free = [unit for unit in units if unit.pk not in blocked]
    return free, overlaps


def sync_line_window(line: BookingLine, booking: Booking | None = None):
    booking = booking or line.booking
    line.pickup_at = booking.pickup_at
    line.return_at = booking.return_at
    line.counts_for_overlap = booking.is_active
    return line


def _line_fields(booking: Booking, unit: GearUnit) -> dict:
    return {
        "gear_unit": unit,
        "pickup_at": booking.pickup_at,
        "return_at": booking.return_at,
        "counts_for_overlap": booking.is_active,
    }


def _create_lines(booking: Booking, units: Iterable[GearUnit]):
    lines = [
        BookingLine(booking=booking, **_line_fields(booking, unit)) for unit in units
    ]
    BookingLine.objects.bulk_create(lines)


def upcoming_group_bookings_qs(*, kind: str | None = None):
    now = timezone.now()
    qs = Booking.objects.filter(
        status=Booking.Status.ACTIVE,
        pickup_at__gt=now,
    ).exclude(kind=Booking.Kind.INDIVIDUAL)
    if kind is not None:
        qs = qs.filter(kind=kind)
    return qs


@transaction.atomic
def create_booking(
    *,
    user,
    member: MemberProfile,
    kind: str,
    pickup_at,
    return_at,
    gear_unit_ids: list[int] | None = None,
    notes: str = "",
) -> Booking:
    validate_time_window(pickup_at, return_at)

    if kind == Booking.Kind.INDIVIDUAL:
        member_can_book(user)
        if not gear_unit_ids:
            raise BookingError("Choose at least one item to book.")
        units = list(
            GearUnit.objects.loanable().filter(pk__in=gear_unit_ids).distinct()
        )
        if len(units) != len(set(gear_unit_ids)):
            raise BookingError("One or more selected units are not loanable.")
    elif kind == Booking.Kind.EVENT_GEAR:
        member_can_book_event_gear(user)
        units, overlaps = units_available_for_window(kind, pickup_at, return_at)
        if not units:
            raise BookingOverlapError(
                "Every EVENT GEAR unit is already booked for these times."
            )
    elif kind == Booking.Kind.ALL_GEAR:
        member_can_book_all_gear(user)
        units, overlaps = units_available_for_window(kind, pickup_at, return_at)
        if not units:
            raise BookingOverlapError(
                "Every loanable unit is already booked for these times."
            )
    else:
        raise BookingError(f"Unknown booking kind {kind!r}.")

    if kind == Booking.Kind.INDIVIDUAL:
        overlaps = find_overlaps_for_units(units, pickup_at, return_at)
        if overlaps:
            first = overlaps[0]
            raise BookingOverlapError(
                f"{first.gear_unit} is already booked by "
                f"{first.booked_by_name} for these times."
            )

    booking = Booking.objects.create(
        member=member,
        booked_by=user,
        kind=kind,
        pickup_at=pickup_at,
        return_at=return_at,
        notes=notes,
    )

    try:
        # Savepoint: PostgreSQL refuses further queries after an IntegrityError.
        # Raising below rolls back the booking itself.
        with transaction.atomic():
            _create_lines(booking, units)
    except IntegrityError as exc:
        raise BookingOverlapError(
            "Another booking was created at the same time for one of these units."
        ) from exc

    return booking


@transaction.atomic
def cancel_booking(booking: Booking, *, user=None):
    """Cancel a booking. Members cannot cancel once gear has left the storage."""
    booking = Booking.objects.select_for_update().get(pk=booking.pk)
    if booking.status == Booking.Status.CANCELLED:
        return booking
    if user is not None and not user.is_staff and booking.has_collected_units:
        raise BookingError(
            "Some gear has already been collected, so this booking cannot be "
            "cancelled. Change the return time instead, or contact an admin."
        )
    booking.status = Booking.Status.CANCELLED
    booking.save(update_fields=["status", "updated_at"])
    BookingLine.objects.filter(booking=booking).update(counts_for_overlap=False)
    return booking


@transaction.atomic
def update_booking_times(booking: Booking, *, pickup_at, return_at):
    if booking.status != Booking.Status.ACTIVE:
        raise BookingError("Only active bookings can be edited.")
    validate_time_window(pickup_at, return_at)
    units = [line.gear_unit for line in booking.lines.select_related("gear_unit")]
    overlaps = find_overlaps_for_units(
        units,
        pickup_at,
        return_at,
        exclude_booking_id=booking.pk,
    )
    if overlaps:
        first = overlaps[0]
        raise BookingOverlapError(
            f"{first.gear_unit} would overlap with "
            f"{first.booked_by_name}'s booking."
        )

    booking.pickup_at = pickup_at
    booking.return_at = return_at
    booking.save(update_fields=["pickup_at", "return_at", "updated_at"])
    for line in booking.lines.all():
        sync_line_window(line, booking)
        try:
            line.save(
                update_fields=["pickup_at", "return_at", "counts_for_overlap"]
            )
        except IntegrityError as exc:
            raise BookingOverlapError(
                "These times would overlap another booking for "
                f"{line.gear_unit}."
            ) from exc
    return booking


def sync_group_booking_lines(booking: Booking):
    """Ensure a group booking includes every loanable unit for its kind."""
    if booking.kind == Booking.Kind.INDIVIDUAL:
        return []
    if booking.status != Booking.Status.ACTIVE:
        return []
    if booking.pickup_at <= timezone.now():
        return []

    target_units = {
        unit.pk: unit for unit in loanable_units_for_kind(booking.kind)
    }
    existing = {
        line.gear_unit_id: line
        for line in booking.lines.select_related("gear_unit")
    }

    added = []
    for unit_id, unit in target_units.items():
        if unit_id in existing:
            continue
        overlap = (
            active_lines_overlapping(
                unit, booking.pickup_at, booking.return_at
            )
            .exclude(booking_id=booking.pk)
            .first()
        )
        if overlap is not None:
            continue
        try:
            BookingLine.objects.create(
                booking=booking, **_line_fields(booking, unit)
            )
            added.append(unit)
        except IntegrityError:
            continue
    return added


def sync_unit_to_upcoming_group_bookings(unit: GearUnit):
    """Add or remove a unit from upcoming EVENT / ALL group bookings."""
    if unit.status != GearUnit.Status.LOANABLE:
        remove_unit_from_upcoming_group_bookings(unit)
        return {"added": [], "removed": []}

    added = []
    removed = []

    for booking in upcoming_group_bookings_qs():
        if booking.kind == Booking.Kind.EVENT_GEAR and not unit.is_event_gear:
            line = (
                BookingLine.objects.filter(booking=booking, gear_unit=unit)
                .first()
            )
            if line:
                line.delete()
                removed.append(booking)
            continue
        if booking.kind == Booking.Kind.ALL_GEAR or (
            booking.kind == Booking.Kind.EVENT_GEAR and unit.is_event_gear
        ):
            if BookingLine.objects.filter(
                booking=booking, gear_unit=unit
            ).exists():
                continue
            overlap = (
                active_lines_overlapping(
                    unit, booking.pickup_at, booking.return_at
                )
                .exclude(booking_id=booking.pk)
                .first()
            )
            if overlap is not None:
                continue
            try:
                BookingLine.objects.create(
                    booking=booking, **_line_fields(booking, unit)
                )
                added.append(booking)
            except IntegrityError:
                pass
    return {"added": added, "removed": removed}


def remove_unit_from_upcoming_group_bookings(unit: GearUnit):
    """Drop a unit from future group bookings (retire, out of service, re-tag)."""
    removed = []
    for line in BookingLine.objects.filter(
        gear_unit=unit,
        booking__status=Booking.Status.ACTIVE,
        booking__pickup_at__gt=timezone.now(),
    ).exclude(booking__kind=Booking.Kind.INDIVIDUAL):
        booking = line.booking
        line.delete()
        removed.append(booking)
    return removed


def refresh_lines_after_unit_change(
    unit: GearUnit, *, old_tag: str | None = None
):
    """Called when a unit is created or its tag / loanable status changes."""
    if unit.status != GearUnit.Status.LOANABLE:
        return {"added": [], "removed": remove_unit_from_upcoming_group_bookings(unit)}

    if old_tag is not None and old_tag != unit.tag:
        remove_unit_from_upcoming_group_bookings(unit)

    return sync_unit_to_upcoming_group_bookings(unit)


def user_may_manage_booking(booking: Booking, user, profile: MemberProfile | None) -> bool:
    if user.is_staff:
        return True
    if profile is None:
        return False
    return booking.member_id == profile.pk


@dataclass
class ModelAvailability:
    model_id: int
    model_name: str
    category_name: str
    total_loanable: int
    free_count: int
    free_units: list[GearUnit]
    taken: list[tuple[GearUnit, str]]


def availability_by_model(
    pickup_at,
    return_at,
    *,
    exclude_booking_id=None,
) -> list[ModelAvailability]:
    """Loanable units grouped by model with overlap info for the booking window."""
    validate_time_window(pickup_at, return_at)
    units = list(
        GearUnit.objects.loanable().select_related("model", "model__category")
    )
    overlaps = find_overlaps_for_units(
        units,
        pickup_at,
        return_at,
        exclude_booking_id=exclude_booking_id,
    )
    overlap_by_unit = {detail.gear_unit.pk: detail for detail in overlaps}
    by_model: dict[int, ModelAvailability] = {}
    for unit in units:
        bucket = by_model.get(unit.model_id)
        if bucket is None:
            bucket = ModelAvailability(
                model_id=unit.model_id,
                model_name=unit.model.name,
                category_name=unit.model.category.name,
                total_loanable=0,
                free_count=0,
                free_units=[],
                taken=[],
            )
            by_model[unit.model_id] = bucket
        bucket.total_loanable += 1
        conflict = overlap_by_unit.get(unit.pk)
        if conflict is None:
            bucket.free_count += 1
            bucket.free_units.append(unit)
        else:
            bucket.taken.append((unit, conflict.booked_by_name))
    return sorted(
        by_model.values(),
        key=lambda row: (row.category_name.lower(), row.model_name.lower()),
    )


@transaction.atomic
def update_individual_booking_units(
    booking: Booking, *, gear_unit_ids: list[int], user=None
):
    if booking.kind != Booking.Kind.INDIVIDUAL:
        raise BookingError("Only individual bookings can change units.")
    if booking.status != Booking.Status.ACTIVE:
        raise BookingError("Only active bookings can be edited.")
    if not gear_unit_ids:
        raise BookingError("Choose at least one item to book.")

    booking = Booking.objects.select_for_update().get(pk=booking.pk)
    picked_lines = list(
        booking.lines.filter(picked_up_at__isnull=False).select_related("gear_unit")
    )
    picked_unit_ids = {line.gear_unit_id for line in picked_lines}
    requested = set(gear_unit_ids)
    if not picked_unit_ids.issubset(requested):
        raise BookingError(
            "Units that are already picked up cannot be removed from the booking."
        )

    units = list(
        GearUnit.objects.loanable().filter(pk__in=gear_unit_ids).distinct()
    )
    if len(units) != len(requested):
        raise BookingError("One or more selected units are not loanable.")

    overlaps = find_overlaps_for_units(
        units,
        booking.pickup_at,
        booking.return_at,
        exclude_booking_id=booking.pk,
    )
    if overlaps:
        first = overlaps[0]
        raise BookingOverlapError(
            f"{first.gear_unit} would overlap with "
            f"{first.booked_by_name}'s booking."
        )

    for line in booking.lines.filter(picked_up_at__isnull=True):
        line.delete()

    existing_ids = set(
        booking.lines.values_list("gear_unit_id", flat=True)
    )
    to_add = [unit for unit in units if unit.pk not in existing_ids]
    try:
        _create_lines(booking, to_add)
    except IntegrityError as exc:
        raise BookingOverlapError(
            "Another booking was created at the same time for one of these units."
        ) from exc
    return booking


def swap_targets_for_line(line: BookingLine) -> list[GearUnit]:
    """Other loanable units of the same model free for this line's window."""
    if line.is_picked_up:
        return []
    free, _ = units_available_for_window(
        Booking.Kind.INDIVIDUAL,
        line.pickup_at,
        line.return_at,
        exclude_booking_id=line.booking_id,
    )
    return [
        unit
        for unit in free
        if unit.model_id == line.gear_unit.model_id
        and unit.pk != line.gear_unit_id
    ]


@transaction.atomic
def swap_booking_line_unit(line: BookingLine, *, new_unit: GearUnit, user):
    if line.is_picked_up:
        raise BookingError("This unit has already been picked up.")
    if new_unit.status != GearUnit.Status.LOANABLE:
        raise BookingError("That unit is not available to loan.")
    if new_unit.model_id != line.gear_unit.model_id:
        raise BookingError("Swap units must be the same gear model.")
    if new_unit.pk == line.gear_unit_id:
        return line

    overlaps = find_overlaps_for_units(
        [new_unit],
        line.pickup_at,
        line.return_at,
        exclude_booking_id=line.booking_id,
    )
    if overlaps:
        first = overlaps[0]
        raise BookingOverlapError(
            f"{new_unit} is already booked by {first.booked_by_name}."
        )

    line.gear_unit = new_unit
    try:
        line.save(update_fields=["gear_unit"])
    except IntegrityError as exc:
        raise BookingOverlapError(
            "That unit was just booked by someone else."
        ) from exc
    return line


@transaction.atomic
def report_pickup_problem(
    line: BookingLine,
    *,
    user,
    title: str,
    details: str = "",
    severity: str = ConditionReport.Severity.MINOR,
) -> ConditionReport:
    if not title.strip():
        raise BookingError("Describe the problem briefly.")
    return ConditionReport.objects.create(
        unit=line.gear_unit,
        title=title.strip(),
        details=details.strip(),
        severity=severity,
        reported_by=user,
    )


@transaction.atomic
def confirm_pickup_lines(
    booking: Booking,
    *,
    user,
    line_ids: list[int],
    swap_unit_by_line: dict[int, int] | None = None,
) -> list[BookingLine]:
    """Mark selected lines as collected; optional per-line unit swaps first."""
    if booking.status != Booking.Status.ACTIVE:
        raise BookingError("This booking is not active.")

    swap_unit_by_line = swap_unit_by_line or {}
    booking = Booking.objects.select_for_update().get(pk=booking.pk)
    lines = list(
        booking.lines.filter(pk__in=line_ids).select_related("gear_unit")
    )
    if len(lines) != len(set(line_ids)):
        raise BookingError("One or more selected items are not on this booking.")

    now = timezone.now()
    confirmed = []
    for line in lines:
        if line.is_picked_up:
            continue
        swap_id = swap_unit_by_line.get(line.pk)
        if swap_id:
            new_unit = GearUnit.objects.filter(pk=swap_id).first()
            if new_unit is None:
                raise BookingError("Invalid swap unit selected.")
            swap_booking_line_unit(line, new_unit=new_unit, user=user)
            line.refresh_from_db()
        line.picked_up_at = now
        line.picked_up_by = user
        line.save(update_fields=["picked_up_at", "picked_up_by"])
        confirmed.append(line)
    return confirmed