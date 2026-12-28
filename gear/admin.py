"""Django admin for the gear inventory.

Admins can add and re-tag units, change categories, and take units out of
service or retire them here. Booking-related consequences (e.g. showing
affected bookings when a booked unit goes out of service, or adding new
units to upcoming group bookings) are layered on in the booking step.
"""

from django.contrib import admin
from django.db.models import Count, Q

from .models import Category, ConditionReport, GearModel, GearUnit


@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    list_display = ("name", "model_count", "unit_count", "description")
    search_fields = ("name", "description")

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .annotate(
                _model_count=Count("models", distinct=True),
                _unit_count=Count("models__units", distinct=True),
            )
        )

    @admin.display(description="Models", ordering="_model_count")
    def model_count(self, obj):
        return obj._model_count

    @admin.display(description="Units", ordering="_unit_count")
    def unit_count(self, obj):
        return obj._unit_count


class GearUnitInline(admin.TabularInline):
    model = GearUnit
    extra = 1
    fields = ("unit_number", "tag", "status", "label", "serial_number", "location")
    show_change_link = True


@admin.register(GearModel)
class GearModelAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "category",
        "unit_count",
        "loanable_count",
        "event_loanable_count",
    )
    list_filter = ("category",)
    search_fields = ("name", "description", "units__label", "units__serial_number")
    inlines = (GearUnitInline,)
    autocomplete_fields = ("category",)

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .annotate(
                _unit_count=Count("units", distinct=True),
                _loanable_count=Count(
                    "units",
                    filter=Q(units__status=GearUnit.Status.LOANABLE),
                    distinct=True,
                ),
                _event_loanable_count=Count(
                    "units",
                    filter=Q(
                        units__status=GearUnit.Status.LOANABLE,
                        units__tag=GearUnit.Tag.EVENT,
                    ),
                    distinct=True,
                ),
            )
        )

    @admin.display(description="Units", ordering="_unit_count")
    def unit_count(self, obj):
        return obj._unit_count

    @admin.display(description="Loanable units", ordering="_loanable_count")
    def loanable_count(self, obj):
        return obj._loanable_count

    @admin.display(
        description="Loanable EVENT GEAR units", ordering="_event_loanable_count"
    )
    def event_loanable_count(self, obj):
        return obj._event_loanable_count


class ConditionReportInline(admin.TabularInline):
    model = ConditionReport
    extra = 0
    fields = ("title", "severity", "resolved", "reported_at")
    readonly_fields = ("reported_at",)
    show_change_link = True
    can_delete = False


@admin.register(GearUnit)
class GearUnitAdmin(admin.ModelAdmin):
    list_display = (
        "display_label",
        "unit_number",
        "tag",
        "status",
        "serial_number",
        "location",
        "report_count",
    )
    list_filter = ("tag", "status", ("model__category", admin.RelatedFieldListFilter))
    search_fields = (
        "label",
        "model__name",
        "serial_number",
        "condition_notes",
        "location",
    )
    list_editable = ("tag", "status")
    autocomplete_fields = ("model",)
    readonly_fields = ("created_at", "updated_at")
    inlines = (ConditionReportInline,)
    actions = (
        "mark_event_gear",
        "mark_non_event_gear",
        "mark_loanable",
        "mark_not_loanable",
        "mark_out_of_service",
        "mark_retired",
    )

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .select_related("model", "model__category")
            .annotate(_report_count=Count("condition_reports", distinct=True))
        )

    @admin.display(description="Label")
    def display_label(self, obj):
        return obj.display_label

    @admin.display(description="Condition reports", ordering="_report_count")
    def report_count(self, obj):
        return obj._report_count

    # -- actions ------------------------------------------------------
    # NOTE: once bookings exist these actions must also surface affected
    # upcoming bookings (and group bookings must pick up re-tagged or new
    # units). That logic lives with the booking step, not here.

    def _save_units(self, queryset, **fields):
        count = 0
        for unit in queryset:
            for name, value in fields.items():
                setattr(unit, name, value)
            unit.save(update_fields=[*fields.keys(), "updated_at"])
            count += 1
        return count

    @admin.action(description="Tag selected units as EVENT GEAR")
    def mark_event_gear(self, request, queryset):
        updated = self._save_units(queryset, tag=GearUnit.Tag.EVENT)
        self.message_user(request, f"{updated} unit(s) tagged EVENT GEAR.")

    @admin.action(description="Tag selected units as NON-EVENT GEAR")
    def mark_non_event_gear(self, request, queryset):
        updated = self._save_units(queryset, tag=GearUnit.Tag.NON_EVENT)
        self.message_user(request, f"{updated} unit(s) tagged NON-EVENT GEAR.")

    @admin.action(description="Mark selected units loanable")
    def mark_loanable(self, request, queryset):
        updated = self._save_units(queryset, status=GearUnit.Status.LOANABLE)
        self.message_user(request, f"{updated} unit(s) marked loanable.")

    @admin.action(description="Mark selected units not loanable")
    def mark_not_loanable(self, request, queryset):
        updated = self._save_units(queryset, status=GearUnit.Status.NOT_LOANABLE)
        self.message_user(request, f"{updated} unit(s) marked not loanable.")

    @admin.action(description="Take selected units out of service")
    def mark_out_of_service(self, request, queryset):
        updated = self._save_units(queryset, status=GearUnit.Status.OUT_OF_SERVICE)
        self.message_user(request, f"{updated} unit(s) taken out of service.")

    @admin.action(description="Retire selected units (history is kept)")
    def mark_retired(self, request, queryset):
        updated = self._save_units(queryset, status=GearUnit.Status.RETIRED)
        self.message_user(request, f"{updated} unit(s) retired.")


@admin.register(ConditionReport)
class ConditionReportAdmin(admin.ModelAdmin):
    list_display = ("title", "unit", "severity", "resolved", "reported_at", "reported_by")
    list_filter = ("severity", "resolved", "reported_at")
    search_fields = ("title", "details", "unit__label", "unit__model__name", "unit__serial_number")
    autocomplete_fields = ("unit", "reported_by", "resolved_by")
    readonly_fields = ("reported_at",)
