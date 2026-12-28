"""Who-has-what summary, unit history, and CSV export helpers."""

import csv
from dataclasses import dataclass

from django.utils import timezone

from gear.models import ConditionReport, GearUnit

from .models import Booking, BookingLine


@dataclass
class SummaryGroup:
    key: int
    title: str
    subtitle: str
    lines: list
    unit: GearUnit | None = None


def default_summary_window(now=None):
    """Default 7-day window starting at the beginning of today (local time)."""
    now = now or timezone.now()
    local_now = timezone.localtime(now)
    start = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
    end = start + timezone.timedelta(days=7)
    return start, end


def summary_lines_queryset(
    start_at,
    end_at,
    *,
    category_id=None,
    tag=None,
    pickup_status=None,
):
    """Active booking lines overlapping [start_at, end_at) with optional filters."""
    qs = (
        BookingLine.objects.filter(
            counts_for_overlap=True,
            booking__status=Booking.Status.ACTIVE,
            pickup_at__lt=end_at,
            return_at__gt=start_at,
        )
        .select_related(
            "booking",
            "booking__member",
            "booking__booked_by",
            "gear_unit",
            "gear_unit__model",
            "gear_unit__model__category",
            "picked_up_by",
        )
    )
    if category_id:
        qs = qs.filter(gear_unit__model__category_id=category_id)
    if tag:
        qs = qs.filter(gear_unit__tag=tag)
    if pickup_status == "picked_up":
        qs = qs.filter(picked_up_at__isnull=False)
    elif pickup_status == "not_collected":
        qs = qs.filter(picked_up_at__isnull=True)
    return qs


def group_summary_lines(lines_qs, group_by="person"):
    """Group summary lines either by borrower ('person') or by gear unit ('gear')."""
    if group_by == "gear":
        ordered = list(
            lines_qs.order_by(
                "gear_unit__model__category__name",
                "gear_unit__model__name",
                "gear_unit__unit_number",
                "pickup_at",
                "pk",
            )
        )
        groups = {}
        for line in ordered:
            unit = line.gear_unit
            if unit.pk not in groups:
                subtitle = f"{unit.model.category.name} · {unit.get_tag_display()}"
                groups[unit.pk] = SummaryGroup(
                    key=unit.pk,
                    title=unit.display_label,
                    subtitle=subtitle,
                    lines=[],
                    unit=unit,
                )
            groups[unit.pk].lines.append(line)
        return list(groups.values())

    ordered = list(
        lines_qs.order_by(
            "booking__member__display_name",
            "pickup_at",
            "gear_unit__model__name",
            "gear_unit__unit_number",
            "pk",
        )
    )
    groups = {}
    for line in ordered:
        member = line.booking.member
        if member.pk not in groups:
            groups[member.pk] = SummaryGroup(
                key=member.pk,
                title=member.display_name,
                subtitle=member.telegram_handle or "",
                lines=[],
            )
        groups[member.pk].lines.append(line)
    return list(groups.values())


def unit_history_data(unit: GearUnit):
    """Return full booking/pickup history and condition reports for a unit."""
    booking_lines = list(
        BookingLine.objects.filter(gear_unit=unit)
        .select_related(
            "booking",
            "booking__member",
            "booking__booked_by",
            "picked_up_by",
        )
        .order_by("-pickup_at", "-created_at")
    )
    condition_reports = list(
        ConditionReport.objects.filter(unit=unit)
        .select_related("reported_by", "resolved_by")
        .order_by("-reported_at")
    )
    return {
        "unit": unit,
        "booking_lines": booking_lines,
        "condition_reports": condition_reports,
    }


def _fmt_local(dt):
    if dt is None:
        return ""
    return timezone.localtime(dt).strftime("%Y-%m-%d %H:%M")


def write_summary_csv(lines, out):
    """Write summary booking lines as CSV to a file-like object."""
    writer = csv.writer(out)
    writer.writerow(
        [
            "Member",
            "Telegram",
            "Unit",
            "Model",
            "Category",
            "Tag",
            "Booking kind",
            "Pickup",
            "Return",
            "Pickup status",
            "Picked up at",
            "Picked up by",
            "Notes",
        ]
    )
    for line in lines:
        member = line.booking.member
        unit = line.gear_unit
        writer.writerow(
            [
                member.display_name,
                member.telegram_handle,
                unit.display_label,
                unit.model.name,
                unit.model.category.name,
                unit.get_tag_display(),
                line.booking.get_kind_display(),
                _fmt_local(line.pickup_at),
                _fmt_local(line.return_at),
                line.pickup_status_label,
                _fmt_local(line.picked_up_at),
                str(line.picked_up_by) if line.picked_up_by else "",
                line.booking.notes,
            ]
        )
