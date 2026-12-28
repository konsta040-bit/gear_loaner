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
)
from .models import Booking
from .services import (
    BookingError,
    BookingOverlapError,
    availability_by_model,
    cancel_booking,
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
    default_summary_window,
    group_summary_lines,
    summary_lines_queryset,
    unit_history_data,
    write_summary_csv,
)

SESSION_WINDOW_KEY = "booking_window"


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
    return pickup, ret


def _fmt_dt_local(dt):
    local = timezone.localtime(dt)
    return local.strftime("%Y-%m-%dT%H:%M")


def _booking_error_message(exc):
    if isinstance(exc, BookingOverlapError):
        return str(exc) or "Those times overlap another booking."
    return str(exc)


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
        initial = {}
        if pickup and ret:
            initial = {
                "pickup_at": _fmt_dt_local(pickup),
                "return_at": _fmt_dt_local(ret),
            }
        form = DateTimeWindowForm(initial=initial)
    return render(request, "bookings/start.html", {"form": form})


@require_http_methods(["GET"])
def booking_availability(request):
    profile = _require_profile(request)
    pickup, ret = _load_window(request)
    if pickup is None:
        messages.info(request, "Choose pickup and return times first.")
        return redirect("bookings:start")

    by_model = availability_by_model(pickup, ret)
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


@require_http_methods(["GET", "POST"])
def booking_create_individual(request):
    profile = _require_profile(request)
    try:
        member_can_book(request.user)
    except Exception as exc:
        messages.error(request, str(exc))
        return redirect("bookings:start")

    pickup, ret = _load_window(request)
    if pickup is None:
        return redirect("bookings:start")

    by_model = availability_by_model(pickup, ret)
    unit_choices = []
    for row in by_model:
        for unit in row.free_units:
            unit_choices.append(
                (str(unit.pk), f"{unit.display_label} ({row.model_name})")
            )

    if request.method == "POST":
        form = IndividualUnitsForm(request.POST, unit_choices=unit_choices)
        notes_form = NotesForm(request.POST)
        if form.is_valid() and notes_form.is_valid():
            ids = [int(pk) for pk in form.cleaned_data["gear_unit_ids"]]
            try:
                booking = create_booking(
                    user=request.user,
                    member=profile,
                    kind=Booking.Kind.INDIVIDUAL,
                    pickup_at=pickup,
                    return_at=ret,
                    gear_unit_ids=ids,
                    notes=notes_form.cleaned_data["notes"],
                )
            except (BookingError, BookingOverlapError) as exc:
                messages.error(request, _booking_error_message(exc))
            else:
                del request.session[SESSION_WINDOW_KEY]
                messages.success(request, "Booking confirmed.")
                return redirect("bookings:detail", pk=booking.pk)
    else:
        form = IndividualUnitsForm(unit_choices=unit_choices)
        notes_form = NotesForm()

    return render(
        request,
        "bookings/create_individual.html",
        {
            "form": form,
            "notes_form": notes_form,
            "pickup_at": pickup,
            "return_at": ret,
            "by_model": by_model,
        },
    )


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


@require_http_methods(["GET", "POST"])
def booking_edit(request, pk):
    booking, profile = _get_booking_for_user(request, pk)
    if booking.status != Booking.Status.ACTIVE:
        messages.error(request, "Only active bookings can be edited.")
        return redirect("bookings:detail", pk=pk)

    unit_choices = []
    if booking.kind == Booking.Kind.INDIVIDUAL:
        by_model = availability_by_model(
            booking.pickup_at,
            booking.return_at,
            exclude_booking_id=booking.pk,
        )
        for row in by_model:
            for unit in row.free_units:
                unit_choices.append(
                    (str(unit.pk), f"{unit.display_label} ({row.model_name})")
                )
        for line in booking.lines.filter(picked_up_at__isnull=False):
            unit = line.gear_unit
            unit_choices.append(
                (str(unit.pk), f"{unit.display_label} (picked up — keep)")
            )
        # Deduplicate while preserving order
        seen = set()
        deduped = []
        for pk_str, label in unit_choices:
            if pk_str in seen:
                continue
            seen.add(pk_str)
            deduped.append((pk_str, label))
        unit_choices = deduped
        initial_units = [
            str(pk)
            for pk in booking.lines.values_list("gear_unit_id", flat=True)
        ]
    else:
        initial_units = []

    if request.method == "POST":
        form = EditBookingForm(
            request.POST,
            booking=booking,
            unit_choices=unit_choices,
        )
        if form.is_valid():
            pickup = form.cleaned_data["pickup_at"]
            ret = form.cleaned_data["return_at"]
            if timezone.is_naive(pickup):
                pickup = timezone.make_aware(pickup)
            if timezone.is_naive(ret):
                ret = timezone.make_aware(ret)
            try:
                if (
                    pickup != booking.pickup_at
                    or ret != booking.return_at
                ):
                    update_booking_times(
                        booking, pickup_at=pickup, return_at=ret
                    )
                    booking.refresh_from_db()
                if booking.kind == Booking.Kind.INDIVIDUAL:
                    ids = [
                        int(x)
                        for x in form.cleaned_data["gear_unit_ids"]
                    ]
                    update_individual_booking_units(
                        booking, gear_unit_ids=ids, user=request.user
                    )
            except (BookingError, BookingOverlapError) as exc:
                messages.error(request, _booking_error_message(exc))
            else:
                messages.success(request, "Booking updated.")
                return redirect("bookings:detail", pk=pk)
    else:
        form = EditBookingForm(
            booking=booking,
            unit_choices=unit_choices,
            initial={
                "pickup_at": _fmt_dt_local(booking.pickup_at),
                "return_at": _fmt_dt_local(booking.return_at),
                "gear_unit_ids": initial_units,
            },
        )

    return render(
        request,
        "bookings/edit.html",
        {"booking": booking, "form": form},
    )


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


def _resolve_summary_filters(request):
    default_start, default_end = default_summary_window()
    if request.GET:
        form = SummaryFilterForm(request.GET)
    else:
        form = SummaryFilterForm(
            initial={
                "start_at": _fmt_dt_local(default_start),
                "end_at": _fmt_dt_local(default_end),
                "group_by": "person",
            }
        )

    start_at, end_at = default_start, default_end
    group_by = "person"
    category = None
    tag = ""
    pickup_status = ""

    if request.GET and form.is_valid():
        cleaned = form.cleaned_data
        start_at = cleaned.get("start_at") or default_start
        end_at = cleaned.get("end_at") or default_end
        if timezone.is_naive(start_at):
            start_at = timezone.make_aware(start_at)
        if timezone.is_naive(end_at):
            end_at = timezone.make_aware(end_at)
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
    }


@require_http_methods(["GET"])
def booking_summary(request):
    _require_profile(request)
    ctx = _resolve_summary_filters(request)
    groups = group_summary_lines(ctx["lines_qs"], group_by=ctx["group_by"])
    total_lines = sum(len(g.lines) for g in groups)
    picked_up_count = sum(
        1 for g in groups for line in g.lines if line.is_picked_up
    )
    query_string = request.GET.urlencode()

    return render(
        request,
        "bookings/summary.html",
        {
            **ctx,
            "groups": groups,
            "total_lines": total_lines,
            "picked_up_count": picked_up_count,
            "not_collected_count": total_lines - picked_up_count,
            "query_string": query_string,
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