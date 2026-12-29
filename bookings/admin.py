from django.contrib import admin, messages

from .models import Booking, BookingLine
from .services import cancel_booking, sync_group_booking_lines


class BookingLineInline(admin.TabularInline):
    model = BookingLine
    extra = 0
    autocomplete_fields = ("gear_unit", "picked_up_by")
    readonly_fields = ("pickup_at", "return_at", "counts_for_overlap", "created_at")
    fields = (
        "gear_unit",
        "pickup_at",
        "return_at",
        "counts_for_overlap",
        "picked_up_at",
        "picked_up_by",
    )


@admin.register(Booking)
class BookingAdmin(admin.ModelAdmin):
    list_display = (
        "member",
        "kind",
        "pickup_at",
        "return_at",
        "status",
        "line_count",
        "booked_by",
    )
    list_filter = ("kind", "status", "pickup_at")
    search_fields = (
        "member__display_name",
        "member__user__username",
        "notes",
        "lines__gear_unit__label",
        "lines__gear_unit__model__name",
    )
    autocomplete_fields = ("member", "booked_by")
    readonly_fields = ("created_at", "updated_at")
    inlines = (BookingLineInline,)
    actions = ("cancel_selected_bookings", "refresh_group_lines")

    @admin.display(description="Units")
    def line_count(self, obj):
        return obj.lines.count()

    @admin.action(description="Cancel selected bookings")
    def cancel_selected_bookings(self, request, queryset):
        count = 0
        for booking in queryset.filter(status=Booking.Status.ACTIVE):
            cancel_booking(booking, user=request.user)
            count += 1
        self.message_user(request, f"{count} booking(s) cancelled.")

    @admin.action(description="Refresh EVENT / ALL group lines from inventory")
    def refresh_group_lines(self, request, queryset):
        total = 0
        for booking in queryset.exclude(kind=Booking.Kind.INDIVIDUAL):
            added = sync_group_booking_lines(booking)
            total += len(added)
        self.message_user(
            request, f"Added {total} unit line(s) across selected group bookings."
        )


@admin.register(BookingLine)
class BookingLineAdmin(admin.ModelAdmin):
    list_display = (
        "gear_unit",
        "member_display",
        "member_telegram",
        "member_email",
        "pickup_at",
        "return_at",
        "counts_for_overlap",
        "picked_up_at",
    )
    list_filter = ("counts_for_overlap", "pickup_at", "booking__kind")
    search_fields = (
        "gear_unit__label",
        "gear_unit__model__name",
        "booking__member__display_name",
        "booking__member__telegram_handle",
        "booking__member__contact_email",
        "booking__member__user__email",
    )
    autocomplete_fields = ("booking", "gear_unit", "picked_up_by")

    def get_queryset(self, request):
        return super().get_queryset(request).select_related(
            "gear_unit__model",
            "booking__member__user",
        )

    @admin.display(description="Member", ordering="booking__member__display_name")
    def member_display(self, obj):
        return obj.booking.member.display_name

    @admin.display(description="Telegram", ordering="booking__member__telegram_handle")
    def member_telegram(self, obj):
        return obj.booking.member.telegram_handle or "—"

    @admin.display(description="Email", ordering="booking__member__contact_email")
    def member_email(self, obj):
        profile = obj.booking.member
        return profile.contact_email or profile.user.email or "—"