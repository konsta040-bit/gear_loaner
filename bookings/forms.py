from datetime import datetime, timedelta

from django import forms
from django.utils import timezone

from gear.models import Category, ConditionReport, GearUnit

from .models import Booking

# Members book in half-hour steps. This is a rule of the booking forms only:
# the services and models accept any time.
HALF_HOUR = timedelta(minutes=30)
HALF_HOUR_CHOICES = [
    (f"{hour:02d}:{minute:02d}",) * 2 for hour in range(24) for minute in (0, 30)
]


def is_half_hour(value):
    return value.minute in (0, 30) and value.second == 0 and value.microsecond == 0


def floor_half_hour(value):
    return value.replace(minute=value.minute // 30 * 30, second=0, microsecond=0)


def ceil_half_hour(value):
    floored = floor_half_hour(value)
    return floored if floored == value else floored + HALF_HOUR


def validate_half_hour(value):
    if not is_half_hour(value):
        raise forms.ValidationError(
            "Choose a time on the hour or half hour, e.g. 10:00 or 10:30.",
            code="not_half_hour",
        )


class HalfHourDateTimeWidget(forms.MultiWidget):
    """Date picker plus a list of half-hour times.

    Phone pickers may ignore `step` on datetime-local inputs, so the time is
    a select. Posts as `<name>_date` and `<name>_time`.
    """

    def __init__(self, attrs=None):
        super().__init__(
            widgets={
                "date": forms.DateInput(attrs={"type": "date"}),
                "time": forms.Select(
                    attrs={"aria-label": "Time"},
                    choices=[("", "Time"), *HALF_HOUR_CHOICES],
                ),
            },
            attrs=attrs,
        )

    def decompress(self, value):
        if not value:
            return ["", ""]
        if isinstance(value, datetime):
            value = value.strftime("%Y-%m-%dT%H:%M")
        date, _, time = value.partition("T")
        return [date, time]

    def value_from_datadict(self, data, files, name):
        date, time = super().value_from_datadict(data, files, name)
        if not date and not time:
            return ""
        return f"{date or ''}T{time or ''}"


class HalfHourDateTimeField(forms.DateTimeField):
    widget = HalfHourDateTimeWidget
    default_validators = [validate_half_hour]


class DateTimeWindowForm(forms.Form):
    pickup_at = HalfHourDateTimeField(label="Pickup")
    return_at = HalfHourDateTimeField(label="Return")

    def clean(self):
        cleaned = super().clean()
        pickup = cleaned.get("pickup_at")
        ret = cleaned.get("return_at")
        if pickup and ret and pickup >= ret:
            raise forms.ValidationError("Return time must be after pickup time.")
        if pickup and pickup < timezone.now():
            self.add_error("pickup_at", "Pickup must be in the future.")
        return cleaned


class NotesForm(forms.Form):
    notes = forms.CharField(
        label="Notes (optional)",
        required=False,
        widget=forms.Textarea(attrs={"rows": 2}),
    )


class IndividualUnitsForm(forms.Form):
    gear_unit_ids = forms.MultipleChoiceField(
        label="Items",
        choices=[],
        widget=forms.CheckboxSelectMultiple,
        error_messages={"required": "Choose at least one item."},
    )

    def __init__(self, *args, unit_choices=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["gear_unit_ids"].choices = unit_choices


class EditBookingForm(forms.Form):
    pickup_at = HalfHourDateTimeField(label="Pickup")
    return_at = HalfHourDateTimeField(label="Return")
    gear_unit_ids = forms.MultipleChoiceField(
        label="Items",
        required=False,
        choices=[],
        widget=forms.CheckboxSelectMultiple,
    )

    def __init__(
        self,
        *args,
        booking: Booking | None = None,
        unit_choices=(),
        units_via_cart=False,
        **kwargs,
    ):
        super().__init__(*args, **kwargs)
        self.booking = booking
        self.units_via_cart = units_via_cart
        self.fields["gear_unit_ids"].choices = unit_choices
        if booking and booking.kind != Booking.Kind.INDIVIDUAL:
            self.fields.pop("gear_unit_ids")
        elif units_via_cart:
            self.fields.pop("gear_unit_ids")

    def clean(self):
        cleaned = super().clean()
        pickup = cleaned.get("pickup_at")
        ret = cleaned.get("return_at")
        if pickup and ret and pickup >= ret:
            raise forms.ValidationError("Return time must be after pickup time.")
        if (
            self.booking
            and self.booking.kind == Booking.Kind.INDIVIDUAL
            and not self.units_via_cart
            and not cleaned.get("gear_unit_ids")
        ):
            raise forms.ValidationError("Choose at least one item.")
        return cleaned


class PickupConfirmForm(forms.Form):
    condition_confirmed = forms.BooleanField(
        label=(
            "I have checked the condition of this gear and confirm that I "
            "have collected it."
        ),
        required=True,
    )


SEVERITY_CHOICES = [
    (ConditionReport.Severity.INFO, "Info"),
    (ConditionReport.Severity.MINOR, "Minor issue"),
    (ConditionReport.Severity.MAJOR, "Major issue"),
    (ConditionReport.Severity.OUT_OF_SERVICE, "Unsafe / out of service"),
]


class ProblemReportForm(forms.Form):
    title = forms.CharField(max_length=200, label="Short summary")
    details = forms.CharField(
        label="Details",
        required=False,
        widget=forms.Textarea(attrs={"rows": 2}),
    )
    severity = forms.ChoiceField(choices=SEVERITY_CHOICES, initial=ConditionReport.Severity.MINOR)


class SummaryFilterForm(forms.Form):
    GROUP_BY_CHOICES = [
        ("person", "By person"),
        ("gear", "By gear"),
    ]
    PICKUP_STATUS_CHOICES = [
        ("", "All pickup statuses"),
        ("picked_up", "Picked up"),
        ("not_collected", "Booked (not collected)"),
    ]

    start_at = forms.DateTimeField(
        label="From",
        required=False,
        widget=forms.DateTimeInput(
            attrs={"type": "datetime-local"},
            format="%Y-%m-%dT%H:%M",
        ),
        input_formats=["%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"],
    )
    end_at = forms.DateTimeField(
        label="To",
        required=False,
        widget=forms.DateTimeInput(
            attrs={"type": "datetime-local"},
            format="%Y-%m-%dT%H:%M",
        ),
        input_formats=["%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"],
    )
    group_by = forms.ChoiceField(
        label="Group by",
        choices=GROUP_BY_CHOICES,
        required=False,
        initial="person",
    )
    category = forms.ModelChoiceField(
        label="Category",
        queryset=Category.objects.all(),
        required=False,
        empty_label="All categories",
    )
    tag = forms.ChoiceField(
        label="Tag",
        choices=[("", "All tags"), *GearUnit.Tag.choices],
        required=False,
    )
    pickup_status = forms.ChoiceField(
        label="Pickup status",
        choices=PICKUP_STATUS_CHOICES,
        required=False,
    )

    def clean(self):
        cleaned = super().clean()
        start = cleaned.get("start_at")
        end = cleaned.get("end_at")
        if start and end and start >= end:
            raise forms.ValidationError("End time must be after start time.")
        return cleaned