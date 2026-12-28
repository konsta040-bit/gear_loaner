from django import forms
from django.utils import timezone

from gear.models import Category, ConditionReport, GearUnit

from .models import Booking


class DateTimeWindowForm(forms.Form):
    pickup_at = forms.DateTimeField(
        label="Pickup",
        widget=forms.DateTimeInput(
            attrs={"type": "datetime-local"},
            format="%Y-%m-%dT%H:%M",
        ),
        input_formats=["%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"],
    )
    return_at = forms.DateTimeField(
        label="Return",
        widget=forms.DateTimeInput(
            attrs={"type": "datetime-local"},
            format="%Y-%m-%dT%H:%M",
        ),
        input_formats=["%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"],
    )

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
    pickup_at = forms.DateTimeField(
        label="Pickup",
        widget=forms.DateTimeInput(
            attrs={"type": "datetime-local"},
            format="%Y-%m-%dT%H:%M",
        ),
        input_formats=["%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"],
    )
    return_at = forms.DateTimeField(
        label="Return",
        widget=forms.DateTimeInput(
            attrs={"type": "datetime-local"},
            format="%Y-%m-%dT%H:%M",
        ),
        input_formats=["%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"],
    )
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
        **kwargs,
    ):
        super().__init__(*args, **kwargs)
        self.booking = booking
        self.fields["gear_unit_ids"].choices = unit_choices
        if booking and booking.kind != Booking.Kind.INDIVIDUAL:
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