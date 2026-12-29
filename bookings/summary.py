"""Who-has-what summary, unit history, and CSV export helpers."""

import csv
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from django.utils import timezone
from django.utils.dateparse import parse_date

from gear.models import ConditionReport, GearUnit

from .models import Booking, BookingLine


@dataclass
class SummaryGroup:
    key: int
    title: str
    subtitle: str
    lines: list
    unit: GearUnit | None = None


def _local_midnight(day):
    return timezone.make_aware(datetime.combine(day, time.min))


def week_start_for(day):
    """Monday of the week containing ``day``."""
    return day - timedelta(days=day.weekday())


def parse_week(raw):
    """Monday of the week in a ``?week=YYYY-MM-DD`` value; bad values mean this week."""
    try:
        day = parse_date(raw or "")
    except ValueError:
        day = None
    # The year limit keeps week arithmetic away from date.min / date.max.
    if day is None or not 2000 <= day.year <= 2100:
        day = timezone.localdate()
    return week_start_for(day)


def week_window(monday):
    """Local Monday 00:00 to the next Monday 00:00, correct across DST changes."""
    return _local_midnight(monday), _local_midnight(monday + timedelta(days=7))


@dataclass
class CalendarEntry:
    """One booking (or one unit, when grouped by gear) in the week calendar."""

    GEAR_PREVIEW = 3

    booking: Booking
    lines: list
    unit: GearUnit | None = None

    @property
    def pickup_at(self):
        return self.lines[0].pickup_at

    @property
    def return_at(self):
        return self.lines[0].return_at

    @property
    def preview_lines(self):
        return self.lines[: self.GEAR_PREVIEW]

    @property
    def more_lines(self):
        return self.lines[self.GEAR_PREVIEW :]

    @property
    def status_label(self):
        collected = sum(1 for line in self.lines if line.is_picked_up)
        if collected == len(self.lines):
            return "Picked up"
        if collected:
            return f"{collected} of {len(self.lines)} picked up"
        return "Not collected"

    @property
    def all_picked_up(self):
        return all(line.is_picked_up for line in self.lines)


@dataclass
class CalendarDay:
    date: date
    is_today: bool


@dataclass
class CalendarBar:
    """One booking row segment across day columns in the week grid."""

    entry: CalendarEntry
    col_start: int  # 0 = Monday … 6 = Sunday
    col_end: int  # exclusive column index (1–7)
    show_pickup_time: bool
    show_return_time: bool
    continues_from_prior_week: bool
    continues_into_next_week: bool
    can_open: bool = False

    @property
    def span_single_day(self):
        return self.col_end - self.col_start == 1


def _entry_column_span(entry: CalendarEntry, monday: date) -> tuple[int | None, int | None]:
    col_start = None
    col_end = None
    for offset in range(7):
        day = monday + timedelta(days=offset)
        day_start = _local_midnight(day)
        day_end = _local_midnight(day + timedelta(days=1))
        if entry.pickup_at < day_end and entry.return_at > day_start:
            if col_start is None:
                col_start = offset
            col_end = offset + 1
    return col_start, col_end


def _column_spans_overlap(a_start, a_end, b_start, b_end) -> bool:
    return a_start < b_end and a_end > b_start


def build_week_calendar(groups, monday, group_by="person"):
    """Header days plus lane-placed bars that span every day a booking covers."""
    entries = []
    for group in groups:
        if group_by == "gear":
            entries.extend(
                CalendarEntry(booking=line.booking, lines=[line], unit=line.gear_unit)
                for line in group.lines
            )
            continue
        by_booking = {}
        for line in group.lines:
            by_booking.setdefault(line.booking_id, []).append(line)
        entries.extend(
            CalendarEntry(booking=lines[0].booking, lines=lines)
            for lines in by_booking.values()
        )
    entries.sort(key=lambda entry: entry.pickup_at)

    week_start = _local_midnight(monday)
    week_end = _local_midnight(monday + timedelta(days=7))
    bars: list[CalendarBar] = []
    for entry in entries:
        col_start, col_end = _entry_column_span(entry, monday)
        if col_start is None:
            continue
        first_day_start = _local_midnight(monday + timedelta(days=col_start))
        last_day_end = _local_midnight(monday + timedelta(days=col_end))
        bars.append(
            CalendarBar(
                entry=entry,
                col_start=col_start,
                col_end=col_end,
                show_pickup_time=entry.pickup_at >= first_day_start,
                show_return_time=entry.return_at <= last_day_end,
                continues_from_prior_week=entry.pickup_at < week_start,
                continues_into_next_week=entry.return_at > week_end,
            )
        )

    bars.sort(
        key=lambda bar: (
            bar.col_start,
            -(bar.col_end - bar.col_start),
            bar.entry.pickup_at,
        )
    )
    lanes: list[list[CalendarBar]] = []
    for bar in bars:
        for lane in lanes:
            if all(
                not _column_spans_overlap(
                    bar.col_start, bar.col_end, other.col_start, other.col_end
                )
                for other in lane
            ):
                lane.append(bar)
                break
        else:
            lanes.append([bar])

    today = timezone.localdate()
    days = [
        CalendarDay(date=monday + timedelta(days=offset), is_today=monday + timedelta(days=offset) == today)
        for offset in range(7)
    ]
    return days, lanes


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
