from datetime import timedelta

from urllib.parse import urlencode

from django.contrib import messages
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.views.decorators.http import require_http_methods

from gear.models import ConditionReport, GearUnit
from members.services import (
    get_member_profile,
    member_can_book,
    member_can_book_all_gear,
    member_can_book_event_gear,
)

from .forms import (
    DateTimeWindowForm,
    EditBookingForm,
    IndividualUnitsForm,
    NotesForm,
    PickupConfirmForm,
    ProblemReportForm,
    SummaryFilterForm,
    ceil_half_hour,
    floor_half_hour,
    is_half_hour,
)
from .models import Booking
from .services import (
    BookingError,
    BookingOverlapError,
    availability_by_model,
    booking_order_key,
    nest_battery_rows_under_bodies,
    cancel_booking,
    category_booking_priority,
    confirm_pickup_lines,
    create_booking,
    report_pickup_problem,
    swap_targets_for_line,
    update_booking_times,
    update_individual_booking_units,
    units_available_for_window,
    user_may_manage_booking,
)
from .summary import (
    build_week_calendar,
    group_summary_lines,
    parse_week,
    summary_lines_queryset,
    unit_history_data,
    week_start_for,
    week_window,
    write_summary_csv,
)

SESSION_WINDOW_KEY = "booking_window"
SESSION_CART_KEY = "booking_cart"


def _require_profile(request):
    profile = get_member_profile(request.user)
    if profile is None and not request.user.is_staff:
        raise Http404
    return profile


def _get_booking_for_user(request, pk):
    booking = get_object_or_404(
        Booking.objects.select_related("member").prefetch_related(
            "lines__gear_unit__model"
        ),
        pk=pk,
    )
    profile = _require_profile(request)
    if not user_may_manage_booking(booking, request.user, profile):
        raise Http404
    return booking, profile


def _store_window(request, pickup_at, return_at):
    request.session[SESSION_WINDOW_KEY] = {
        "pickup_at": pickup_at.isoformat(),
        "return_at": return_at.isoformat(),
    }
    request.session.pop(SESSION_CART_KEY, None)


def _load_window(request):
    raw = request.session.get(SESSION_WINDOW_KEY)
    if not raw:
        return None, None
    pickup = parse_datetime(raw.get("pickup_at", ""))
    ret = parse_datetime(raw.get("return_at", ""))
    if pickup is None or ret is None:
        return None, None
    if timezone.is_naive(pickup):
        pickup = timezone.make_aware(pickup)
    if timezone.is_naive(ret):
        ret = timezone.make_aware(ret)
    if not (is_half_hour(pickup) and is_half_hour(ret)):
        # Stored before half-hour steps were introduced: choose again.
        return None, None
    return pickup, ret


def _unit_choices(units):
    return [(str(unit.pk), unit.display_label) for unit in units]


def _fmt_dt_local(dt):
    local = timezone.localtime(dt)
    return local.strftime("%Y-%m-%dT%H:%M")


def _booking_error_message(exc):
    if isinstance(exc, BookingOverlapError):
        return str(exc) or "Those times overlap another booking."
    return str(exc)


def _sort_availability_rows(rows):
    return sorted(
        rows,
        key=lambda row: (
            category_booking_priority(row.category_name),
            row.category_name.lower(),
            0 if row.tag == GearUnit.Tag.EVENT else 1,
            row.model_name.lower(),
        ),
    )


def _iter_availability_rows(rows):
    for row in rows:
        yield row
        yield from row.nested_rows or []


def _find_availability_row(rows, *, model_id: int, tag: str):
    for row in _iter_availability_rows(rows):
        if row.model_id == model_id and row.tag == tag:
            return row
    return None


def _next_unit_for_row(row, cart_ids: set[int]):
    for unit in sorted(row.free_units, key=lambda u: u.unit_number):
        if unit.pk not in cart_ids:
            return unit
    return None


def _cart_ids(request) -> list[int]:
    raw = request.session.get(SESSION_CART_KEY) or []
    return [int(pk) for pk in raw]


def _save_cart(request, ids: list[int]):
    request.session[SESSION_CART_KEY] = ids
    request.session.modified = True


def _prune_cart_ids(cart_ids, free_unit_pks: set[int]):
    return [pk for pk in cart_ids if pk in free_unit_pks]


def _edit_cart_key(booking_pk: int) -> str:
    return f"booking_edit_cart_{booking_pk}"


def _edit_cart_ids(request, booking_pk: int) -> list[int] | None:
    raw = request.session.get(_edit_cart_key(booking_pk))
    if raw is None:
        return None
    return [int(pk) for pk in raw]


def _save_edit_cart(request, booking_pk: int, ids: list[int]):
    request.session[_edit_cart_key(booking_pk)] = ids
    request.session.modified = True


def _clear_edit_cart(request, booking_pk: int):
    request.session.pop(_edit_cart_key(booking_pk), None)


def _prune_edit_cart_ids(cart_ids, free_unit_pks: set[int], locked_ids: set[int]):
    """Drop units that are no longer free; always keep picked-up lines."""
    return [
        pk
        for pk in cart_ids
        if pk in free_unit_pks or pk in locked_ids
    ]


def _edit_picked_up_ids(booking: Booking) -> set[int]:
    return set(
        booking.lines.filter(picked_up_at__isnull=False).values_list(
            "gear_unit_id", flat=True
        )
    )


@require_http_methods(["GET"])
def booking_list(request):
    profile = _require_profile(request)
    qs = Booking.objects.filter(status=Booking.Status.ACTIVE)
    if not request.user.is_staff:
        qs = qs.filter(member=profile)
    bookings = qs.select_related("member").prefetch_related("lines")[:50]
    return render(
        request,
        "bookings/list.html",
        {"bookings": bookings, "profile": profile},
    )


@require_http_methods(["GET", "POST"])
def booking_start(request):
    _require_profile(request)
    if request.method == "POST":
        form = DateTimeWindowForm(request.POST)
        if form.is_valid():
            pickup = form.cleaned_data["pickup_at"]
            ret = form.cleaned_data["return_at"]
            if timezone.is_naive(pickup):
                pickup = timezone.make_aware(pickup)
            if timezone.is_naive(ret):
                ret = timezone.make_aware(ret)
            _store_window(request, pickup, ret)
            return redirect("bookings:availability")
    else:
        pickup, ret = _load_window(request)
        if pickup is None:
            pickup = ceil_half_hour(timezone.now())
            ret = pickup + timedelta(days=1)
        initial = {
            "pickup_at": _fmt_dt_local(pickup),
            "return_at": _fmt_dt_local(ret),
        }
        form = DateTimeWindowForm(initial=initial)
    return render(request, "bookings/start.html", {"form": form})


@require_http_methods(["GET", "POST"])
def booking_availability(request):
    profile = _require_profile(request)
    pickup, ret = _load_window(request)
    if pickup is None:
        messages.info(request, "Choose pickup and return times first.")
        return redirect("bookings:start")

    by_model = nest_battery_rows_under_bodies(
        _sort_availability_rows(availability_by_model(pickup, ret))
    )
    free_units, _ = units_available_for_window(Booking.Kind.INDIVIDUAL, pickup, ret)
    free_unit_pks = {unit.pk for unit in free_units}
    cart_ids = _prune_cart_ids(_cart_ids(request), free_unit_pks)
    if cart_ids != _cart_ids(request):
        _save_cart(request, cart_ids)
    cart_id_set = set(cart_ids)
    notes_form = NotesForm()
    can_book = True

    if request.method == "POST":
        try:
            member_can_book(request.user)
        except Exception as exc:
            messages.error(request, str(exc))
            return redirect("bookings:start")

        action = request.POST.get("action", "")
        if action == "add":
            try:
                model_id = int(request.POST["model_id"])
                tag = request.POST["tag"]
            except (KeyError, ValueError):
                messages.error(request, "Could not add that item.")
            else:
                row = _find_availability_row(by_model, model_id=model_id, tag=tag)
                if row is None:
                    messages.error(request, "That item is not available.")
                else:
                    unit = _next_unit_for_row(row, cart_id_set)
                    if unit is None:
                        messages.warning(
                            request,
                            f"No more free units for {row.model_name} ({row.tag_label}).",
                        )
                    else:
                        cart_ids.append(unit.pk)
                        _save_cart(request, cart_ids)
                        messages.success(
                            request,
                            f"Added {unit.display_label} — confirm below when ready.",
                        )
            return redirect("bookings:availability")

        if action == "remove":
            try:
                unit_pk = int(request.POST["unit_id"])
            except (KeyError, ValueError):
                messages.error(request, "Could not remove that item.")
            else:
                cart_ids = [pk for pk in cart_ids if pk != unit_pk]
                _save_cart(request, cart_ids)
            return redirect("bookings:availability")

        if action == "clear":
            _save_cart(request, [])
            return redirect("bookings:availability")

        if action == "confirm":
            notes_form = NotesForm(request.POST)
            if not cart_ids:
                messages.error(request, "Add at least one item with Book.")
            elif notes_form.is_valid():
                try:
                    booking = create_booking(
                        user=request.user,
                        member=profile,
                        kind=Booking.Kind.INDIVIDUAL,
                        pickup_at=pickup,
                        return_at=ret,
                        gear_unit_ids=cart_ids,
                        notes=notes_form.cleaned_data["notes"],
                    )
                except (BookingError, BookingOverlapError) as exc:
                    messages.error(request, _booking_error_message(exc))
                else:
                    request.session.pop(SESSION_CART_KEY, None)
                    del request.session[SESSION_WINDOW_KEY]
                    messages.success(request, "Booking confirmed.")
                    return redirect("bookings:detail", pk=booking.pk)
    else:
        try:
            member_can_book(request.user)
        except Exception:
            can_book = False

    def _mark_can_add(rows):
        for row in rows:
            row.can_add_more = _next_unit_for_row(row, cart_id_set) is not None
            if row.nested_rows:
                _mark_can_add(row.nested_rows)

    _mark_can_add(by_model)

    cart_units = sorted(
        GearUnit.objects.filter(pk__in=cart_ids).select_related(
            "model", "model__category"
        ),
        key=booking_order_key,
    )

    event_free, event_overlaps = units_available_for_window(
        Booking.Kind.EVENT_GEAR, pickup, ret
    )
    all_free, all_overlaps = units_available_for_window(
        Booking.Kind.ALL_GEAR, pickup, ret
    )
    event_total = GearUnit.objects.loanable().event_gear().count()
    all_total = GearUnit.objects.loanable().count()

    can_event = profile.can_book_event_gear if profile else False
    can_all = profile.can_book_all_gear if profile else False

    return render(
        request,
        "bookings/availability.html",
        {
            "pickup_at": pickup,
            "return_at": ret,
            "by_model": by_model,
            "model_count": len({row.model_id for row in by_model}),
            "cart_units": cart_units,
            "cart_id_set": cart_id_set,
            "notes_form": notes_form,
            "can_book": can_book,
            "free_unit_count": len(free_units),
            "event_free_count": len(event_free),
            "event_total": event_total,
            "event_overlaps": event_overlaps,
            "all_free_count": len(all_free),
            "all_total": all_total,
            "all_overlaps": all_overlaps,
            "can_event": can_event,
            "can_all": can_all,
        },
    )


booking_create_individual = booking_availability


@require_http_methods(["GET", "POST"])
def booking_create_group(request, kind):
    profile = _require_profile(request)
    if kind not in (Booking.Kind.EVENT_GEAR, Booking.Kind.ALL_GEAR):
        raise Http404

    try:
        if kind == Booking.Kind.EVENT_GEAR:
            member_can_book_event_gear(request.user)
        else:
            member_can_book_all_gear(request.user)
    except Exception as exc:
        messages.error(request, str(exc))
        return redirect("bookings:availability")

    pickup, ret = _load_window(request)
    if pickup is None:
        return redirect("bookings:start")

    free, overlaps = units_available_for_window(kind, pickup, ret)
    total = (
        GearUnit.objects.loanable().event_gear().count()
        if kind == Booking.Kind.EVENT_GEAR
        else GearUnit.objects.loanable().count()
    )

    if request.method == "POST":
        notes_form = NotesForm(request.POST)
        if notes_form.is_valid():
            try:
                booking = create_booking(
                    user=request.user,
                    member=profile,
                    kind=kind,
                    pickup_at=pickup,
                    return_at=ret,
                    notes=notes_form.cleaned_data["notes"],
                )
            except (BookingError, BookingOverlapError) as exc:
                messages.error(request, _booking_error_message(exc))
            else:
                del request.session[SESSION_WINDOW_KEY]
                messages.success(request, "Group booking confirmed.")
                return redirect("bookings:detail", pk=booking.pk)
    else:
        notes_form = NotesForm()

    kind_label = Booking.Kind(kind).label
    return render(
        request,
        "bookings/create_group.html",
        {
            "kind": kind,
            "kind_label": kind_label,
            "notes_form": notes_form,
            "pickup_at": pickup,
            "return_at": ret,
            "free_units": free,
            "overlaps": overlaps,
            "free_count": len(free),
            "total_count": total,
        },
    )


@require_http_methods(["GET", "POST"])
def booking_detail(request, pk):
    from django.conf import settings

    booking, profile = _get_booking_for_user(request, pk)
    lines = list(
        booking.lines.select_related(
            "gear_unit__model", "picked_up_by"
        ).order_by("gear_unit__model__name", "gear_unit__unit_number")
    )
    for line in lines:
        line.swap_targets = swap_targets_for_line(line)

    pickup_open = booking.status == Booking.Status.ACTIVE and any(
        not line.is_picked_up for line in lines
    )

    if request.method == "POST" and pickup_open:
        confirm_form = PickupConfirmForm(request.POST)
        if not confirm_form.is_valid():
            messages.error(
                request,
                "Confirm that you have checked the gear condition before pickup.",
            )
        else:
            line_ids = [
                int(pk)
                for pk in request.POST.getlist("line_ids")
                if pk.isdigit()
            ]
            if not line_ids:
                messages.error(request, "Select at least one unit to pick up.")
            else:
                swap_map = {}
                for line in lines:
                    key = f"swap_{line.pk}"
                    raw = request.POST.get(key, "").strip()
                    if raw.isdigit():
                        swap_map[line.pk] = int(raw)

                try:
                    for line in lines:
                        if str(line.pk) not in {str(i) for i in line_ids}:
                            continue
                        prefix = f"problem_{line.pk}"
                        title = request.POST.get(f"{prefix}_title", "").strip()
                        if not title:
                            continue
                        details = request.POST.get(f"{prefix}_details", "")
                        severity = request.POST.get(
                            f"{prefix}_severity",
                            ConditionReport.Severity.MINOR,
                        )
                        report_pickup_problem(
                            line,
                            user=request.user,
                            title=title,
                            details=details,
                            severity=severity,
                        )
                    confirm_pickup_lines(
                        booking,
                        user=request.user,
                        line_ids=line_ids,
                        swap_unit_by_line=swap_map,
                    )
                except (BookingError, BookingOverlapError) as exc:
                    messages.error(request, _booking_error_message(exc))
                else:
                    messages.success(request, "Pickup recorded.")
                    return redirect("bookings:detail", pk=booking.pk)

    confirm_form = PickupConfirmForm()
    problem_form = ProblemReportForm()
    telegram_handle = settings.GEAR_TEAM_TELEGRAM_HANDLE

    return render(
        request,
        "bookings/detail.html",
        {
            "booking": booking,
            "lines": lines,
            "pickup_open": pickup_open,
            "confirm_form": confirm_form,
            "problem_form": problem_form,
            "telegram_handle": telegram_handle,
            "can_manage": user_may_manage_booking(
                booking, request.user, profile
            ),
        },
    )


def _individual_edit_context(request, booking):
    """Availability table + session cart for editing an individual booking."""
    pickup_at = booking.pickup_at
    return_at = booking.return_at
    by_model = nest_battery_rows_under_bodies(
        _sort_availability_rows(
            availability_by_model(
                pickup_at,
                return_at,
                exclude_booking_id=booking.pk,
            )
        )
    )
    free_units, _ = units_available_for_window(
        Booking.Kind.INDIVIDUAL,
        pickup_at,
        return_at,
        exclude_booking_id=booking.pk,
    )
    free_unit_pks = {unit.pk for unit in free_units}
    picked_up_ids = _edit_picked_up_ids(booking)
    cart_ids = _edit_cart_ids(request, booking.pk)
    if cart_ids is None:
        cart_ids = list(booking.lines.values_list("gear_unit_id", flat=True))
        _save_edit_cart(request, booking.pk, cart_ids)
    pruned = _prune_edit_cart_ids(cart_ids, free_unit_pks, picked_up_ids)
    if pruned != cart_ids:
        cart_ids = pruned
        _save_edit_cart(request, booking.pk, cart_ids)
    cart_id_set = set(cart_ids)

    def _mark_can_add(rows):
        for row in rows:
            row.can_add_more = _next_unit_for_row(row, cart_id_set) is not None
            if row.nested_rows:
                _mark_can_add(row.nested_rows)

    _mark_can_add(by_model)

    cart_units = []
    if cart_ids:
        cart_units = sorted(
            GearUnit.objects.filter(pk__in=cart_ids).select_related(
                "model", "model__category"
            ),
            key=booking_order_key,
        )
    return {
        "pickup_at": pickup_at,
        "return_at": return_at,
        "by_model": by_model,
        "cart_units": cart_units,
        "picked_up_ids": picked_up_ids,
        "can_book": True,
        "free_unit_count": len(free_units),
    }


@require_http_methods(["GET", "POST"])
def booking_edit(request, pk):
    booking, profile = _get_booking_for_user(request, pk)
    if booking.status != Booking.Status.ACTIVE:
        messages.error(request, "Only active bookings can be edited.")
        return redirect("bookings:detail", pk=pk)

    is_individual = booking.kind == Booking.Kind.INDIVIDUAL
    time_initial = {
        "pickup_at": _fmt_dt_local(floor_half_hour(booking.pickup_at)),
        "return_at": _fmt_dt_local(ceil_half_hour(booking.return_at)),
    }

    if request.method == "POST" and is_individual:
        action = request.POST.get("action", "")
        redirect_to = redirect("bookings:edit", pk=pk)

        if action == "add":
            by_model = nest_battery_rows_under_bodies(
                _sort_availability_rows(
                    availability_by_model(
                        booking.pickup_at,
                        booking.return_at,
                        exclude_booking_id=booking.pk,
                    )
                )
            )
            cart_ids = _edit_cart_ids(request, booking.pk) or []
            cart_id_set = set(cart_ids)
            try:
                model_id = int(request.POST["model_id"])
                tag = request.POST["tag"]
            except (KeyError, ValueError):
                messages.error(request, "Could not add that item.")
            else:
                row = _find_availability_row(by_model, model_id=model_id, tag=tag)
                if row is None:
                    messages.error(request, "That item is not available.")
                else:
                    unit = _next_unit_for_row(row, cart_id_set)
                    if unit is None:
                        messages.warning(
                            request,
                            f"No more free units for {row.model_name} ({row.tag_label}).",
                        )
                    else:
                        cart_ids.append(unit.pk)
                        _save_edit_cart(request, booking.pk, cart_ids)
                        messages.success(
                            request,
                            f"Added {unit.display_label} — save below when ready.",
                        )
            return redirect_to

        if action == "remove":
            picked_up_ids = _edit_picked_up_ids(booking)
            try:
                unit_pk = int(request.POST["unit_id"])
            except (KeyError, ValueError):
                messages.error(request, "Could not remove that item.")
            else:
                if unit_pk in picked_up_ids:
                    messages.error(
                        request,
                        "Picked-up units cannot be removed from the booking.",
                    )
                else:
                    cart_ids = _edit_cart_ids(request, booking.pk) or []
                    cart_ids = [pk for pk in cart_ids if pk != unit_pk]
                    _save_edit_cart(request, booking.pk, cart_ids)
            return redirect_to

        if action == "clear":
            picked_up_ids = _edit_picked_up_ids(booking)
            if picked_up_ids:
                messages.error(
                    request,
                    "Clear all is not allowed while units are picked up.",
                )
            else:
                _save_edit_cart(request, booking.pk, [])
            return redirect_to

    if request.method == "POST":
        form = EditBookingForm(
            request.POST,
            booking=booking,
            unit_choices=[],
            units_via_cart=is_individual,
        )
        if form.is_valid():
            pickup = form.cleaned_data["pickup_at"]
            ret = form.cleaned_data["return_at"]
            if timezone.is_naive(pickup):
                pickup = timezone.make_aware(pickup)
            if timezone.is_naive(ret):
                ret = timezone.make_aware(ret)
            try:
                if pickup != booking.pickup_at or ret != booking.return_at:
                    update_booking_times(
                        booking, pickup_at=pickup, return_at=ret
                    )
                    booking.refresh_from_db()
                if is_individual:
                    cart_ids = _edit_cart_ids(request, booking.pk) or []
                    if not cart_ids:
                        raise BookingError("Add at least one item with Book.")
                    update_individual_booking_units(
                        booking, gear_unit_ids=cart_ids, user=request.user
                    )
                    _clear_edit_cart(request, booking.pk)
            except (BookingError, BookingOverlapError) as exc:
                messages.error(request, _booking_error_message(exc))
            else:
                messages.success(request, "Booking updated.")
                return redirect("bookings:detail", pk=pk)
    else:
        form = EditBookingForm(
            booking=booking,
            unit_choices=[],
            units_via_cart=is_individual,
            initial=time_initial,
        )

    context = {
        "booking": booking,
        "form": form,
    }
    if is_individual:
        context.update(_individual_edit_context(request, booking))
    return render(request, "bookings/edit.html", context)


@require_http_methods(["GET", "POST"])
def booking_cancel_view(request, pk):
    booking, profile = _get_booking_for_user(request, pk)
    if booking.status != Booking.Status.ACTIVE:
        messages.info(request, "This booking is already cancelled.")
        return redirect("bookings:detail", pk=pk)

    if request.method == "POST":
        try:
            cancel_booking(booking, user=request.user)
        except BookingError as exc:
            messages.error(request, str(exc))
            return redirect("bookings:detail", pk=pk)
        messages.success(request, "Booking cancelled.")
        return redirect("bookings:list")

    return render(
        request,
        "bookings/cancel.html",
        {"booking": booking},
    )


def _summary_query(request, **overrides):
    """Current filters as a query string, without blanks or any date selection."""
    params = {
        key: value
        for key, value in request.GET.items()
        if value and key not in ("start_at", "end_at", "week")
    }
    return urlencode({**params, **overrides})


def _resolve_summary_filters(request):
    """Resolve filters and period: a custom start/end range, else a Mon–Sun week."""
    form = SummaryFilterForm(request.GET or None)
    week_start = parse_week(request.GET.get("week"))
    start_at, end_at = week_window(week_start)
    is_week = True
    group_by = "person"
    category = None
    tag = ""
    pickup_status = ""

    if request.GET and form.is_valid():
        cleaned = form.cleaned_data
        custom_start = cleaned.get("start_at")
        custom_end = cleaned.get("end_at")
        if custom_start or custom_end:
            is_week = False
            week = timezone.timedelta(days=7)
            start_at = custom_start or custom_end - week
            end_at = custom_end or custom_start + week
            week_start = week_start_for(timezone.localdate(start_at))
        group_by = cleaned.get("group_by") or "person"
        category = cleaned.get("category")
        tag = cleaned.get("tag") or ""
        pickup_status = cleaned.get("pickup_status") or ""

    lines_qs = summary_lines_queryset(
        start_at,
        end_at,
        category_id=category.pk if category else None,
        tag=tag or None,
        pickup_status=pickup_status or None,
    )
    return {
        "form": form,
        "start_at": start_at,
        "end_at": end_at,
        "group_by": group_by,
        "category": category,
        "tag": tag,
        "pickup_status": pickup_status,
        "lines_qs": lines_qs,
        "is_week": is_week,
        "week_start": week_start,
        # Reproduces exactly this period and these filters on other pages.
        "query_string": (
            _summary_query(request, week=week_start.isoformat())
            if is_week
            else request.GET.urlencode()
        ),
    }


@require_http_methods(["GET"])
def booking_summary(request):
    profile = _require_profile(request)
    ctx = _resolve_summary_filters(request)
    groups = group_summary_lines(ctx["lines_qs"], group_by=ctx["group_by"])
    total_lines = sum(len(g.lines) for g in groups)
    picked_up_count = sum(
        1 for g in groups for line in g.lines if line.is_picked_up
    )

    week_start = ctx["week_start"]
    week = timezone.timedelta(days=7)
    week_days = []
    week_lanes = []
    week_lane_count = 1
    if ctx["is_week"]:
        week_days, week_lanes = build_week_calendar(
            groups, week_start, ctx["group_by"]
        )
        for lane in week_lanes:
            for bar in lane:
                # The detail page is a 404 for anyone who can't manage the booking.
                bar.can_open = user_may_manage_booking(
                    bar.entry.booking, request.user, profile
                )
        week_lane_count = max(len(week_lanes), 1)

    return render(
        request,
        "bookings/summary.html",
        {
            **ctx,
            "groups": groups,
            "total_lines": total_lines,
            "picked_up_count": picked_up_count,
            "not_collected_count": total_lines - picked_up_count,
            "week_days": week_days,
            "week_lanes": week_lanes,
            "week_lane_count": week_lane_count,
            "week_end": week_start + timezone.timedelta(days=6),
            "prev_week_query": _summary_query(
                request, week=(week_start - week).isoformat()
            ),
            "this_week_query": _summary_query(request),
            "next_week_query": _summary_query(
                request, week=(week_start + week).isoformat()
            ),
            "range_week_query": _summary_query(
                request, week=week_start.isoformat()
            ),
            "is_current_week": week_start == week_start_for(timezone.localdate()),
        },
    )


@require_http_methods(["GET"])
def booking_summary_print(request):
    _require_profile(request)
    ctx = _resolve_summary_filters(request)
    groups = group_summary_lines(ctx["lines_qs"], group_by=ctx["group_by"])
    total_lines = sum(len(g.lines) for g in groups)
    return render(
        request,
        "bookings/summary_print.html",
        {
            **ctx,
            "groups": groups,
            "total_lines": total_lines,
            "generated_at": timezone.now(),
        },
    )


@require_http_methods(["GET"])
def booking_summary_csv(request):
    _require_profile(request)
    ctx = _resolve_summary_filters(request)
    lines = ctx["lines_qs"].order_by(
        "pickup_at",
        "booking__member__display_name",
        "gear_unit__model__name",
        "gear_unit__unit_number",
    )
    start_str = timezone.localtime(ctx["start_at"]).strftime("%Y%m%d")
    end_str = timezone.localtime(ctx["end_at"]).strftime("%Y%m%d")
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = (
        f'attachment; filename="gear-summary-{start_str}-{end_str}.csv"'
    )
    write_summary_csv(lines, response)
    return response


@require_http_methods(["GET"])
def unit_history(request, unit_id):
    _require_profile(request)
    unit = get_object_or_404(
        GearUnit.objects.select_related("model", "model__category"),
        pk=unit_id,
    )
    history = unit_history_data(unit)
    return render(
        request,
        "bookings/unit_history.html",
        history,
    )