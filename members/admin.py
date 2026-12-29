from django.contrib import admin, messages
from django.contrib.auth import get_user_model
from django.contrib.auth.admin import UserAdmin as DjangoUserAdmin
from django.db.models import Count, Q
from django.utils import timezone
from django.utils.html import format_html

from .models import AccessToken, MemberProfile, PendingMemberProfile
from .services import build_access_url

User = get_user_model()


def approve_membership(modeladmin, request, queryset):
    updated = queryset.filter(is_member=False).update(is_member=True)
    if updated:
        modeladmin.message_user(
            request,
            f"Approved club membership for {updated} account(s).",
            level=messages.SUCCESS,
        )


approve_membership.short_description = (
    "Approve membership (board confirmed club membership)"
)


class MemberProfileInline(admin.StackedInline):
    model = MemberProfile
    can_delete = False
    fk_name = "user"
    extra = 0
    fields = (
        "display_name",
        "telegram_handle",
        "contact_email",
        "is_member",
        "terms_accepted_at",
        "can_book_event_gear",
        "can_book_all_gear",
        "is_active_member",
        "notes",
    )


class CustomUserAdmin(DjangoUserAdmin):
    inlines = (MemberProfileInline,)
    list_display = (
        "username",
        "member_display_name",
        "is_member",
        "terms_ok",
        "is_active_member",
        "can_book_event_gear",
        "can_book_all_gear",
        "is_active",
        "is_staff",
    )
    list_filter = (
        "is_staff",
        "is_active",
        "member_profile__is_member",
        "member_profile__is_active_member",
        "member_profile__can_book_event_gear",
        "member_profile__can_book_all_gear",
    )
    search_fields = (
        "username",
        "email",
        "member_profile__display_name",
        "member_profile__telegram_handle",
    )
    actions = ("generate_invite_links", "generate_password_reset_links")

    @admin.display(description="Name")
    def member_display_name(self, obj):
        try:
            return obj.member_profile.display_name
        except MemberProfile.DoesNotExist:
            return "—"

    @admin.display(description="Member", boolean=True)
    def is_member(self, obj):
        try:
            return obj.member_profile.is_member
        except MemberProfile.DoesNotExist:
            return False

    @admin.display(description="Terms", boolean=True)
    def terms_ok(self, obj):
        try:
            return obj.member_profile.terms_accepted
        except MemberProfile.DoesNotExist:
            return False

    @admin.display(description="Active member", boolean=True)
    def is_active_member(self, obj):
        try:
            return obj.member_profile.is_active_member
        except MemberProfile.DoesNotExist:
            return False

    @admin.display(description="EVENT GEAR", boolean=True)
    def can_book_event_gear(self, obj):
        try:
            return obj.member_profile.can_book_event_gear
        except MemberProfile.DoesNotExist:
            return False

    @admin.display(description="ALL GEAR", boolean=True)
    def can_book_all_gear(self, obj):
        try:
            return obj.member_profile.can_book_all_gear
        except MemberProfile.DoesNotExist:
            return False

    @admin.action(description="Generate one-time invite link(s) (copy from message)")
    def generate_invite_links(self, request, queryset):
        links = []
        for user in queryset:
            if not hasattr(user, "member_profile"):
                self.message_user(
                    request,
                    f"Skipped {user.username}: no member profile.",
                    level=messages.WARNING,
                )
                continue
            token = AccessToken.create_for_user(
                user=user,
                purpose=AccessToken.Purpose.INVITE,
                created_by=request.user,
            )
            links.append(build_access_url(request, token))
        if links:
            text = "Invite link(s):\n" + "\n".join(links)
            self.message_user(request, format_html("<pre>{}</pre>", text))

    @admin.action(description="Generate password reset link(s) (copy from message)")
    def generate_password_reset_links(self, request, queryset):
        links = []
        for user in queryset:
            token = AccessToken.create_for_user(
                user=user,
                purpose=AccessToken.Purpose.PASSWORD_RESET,
                created_by=request.user,
            )
            links.append(build_access_url(request, token))
        if links:
            text = "Password reset link(s):\n" + "\n".join(links)
            self.message_user(request, format_html("<pre>{}</pre>", text))


try:
    admin.site.unregister(User)
except admin.sites.NotRegistered:
    pass
admin.site.register(User, CustomUserAdmin)


@admin.register(MemberProfile)
class MemberProfileAdmin(admin.ModelAdmin):
    list_display = (
        "display_name",
        "user",
        "telegram_handle",
        "is_member",
        "terms_accepted",
        "is_active_member",
        "can_book_event_gear",
        "can_book_all_gear",
        "future_booking_count",
    )
    list_filter = (
        "is_member",
        "is_active_member",
        "can_book_event_gear",
        "can_book_all_gear",
    )
    search_fields = ("display_name", "user__username", "telegram_handle", "contact_email")
    autocomplete_fields = ("user",)
    readonly_fields = ("created_at", "updated_at")
    actions = (
        "approve_membership",
        "generate_invite_links",
        "generate_password_reset_links",
    )
    approve_membership = approve_membership

    def get_queryset(self, request):
        qs = super().get_queryset(request)
        return qs.annotate(
            _future_bookings=Count(
                "bookings",
                filter=Q(
                    bookings__status="active",
                    bookings__pickup_at__gt=timezone.now(),
                ),
                distinct=True,
            )
        )

    @admin.display(description="Future bookings", ordering="_future_bookings")
    def future_booking_count(self, obj):
        count = getattr(obj, "_future_bookings", None)
        if count is None:
            return "—"
        return count

    @admin.display(description="Terms accepted", boolean=True)
    def terms_accepted(self, obj):
        return obj.terms_accepted

    @admin.action(description="Generate one-time invite link(s)")
    def generate_invite_links(self, request, queryset):
        links = []
        for profile in queryset:
            token = AccessToken.create_for_user(
                user=profile.user,
                purpose=AccessToken.Purpose.INVITE,
                created_by=request.user,
            )
            links.append(build_access_url(request, token))
        if links:
            self.message_user(
                request, format_html("<pre>{}</pre>", "\n".join(links))
            )

    @admin.action(description="Generate password reset link(s)")
    def generate_password_reset_links(self, request, queryset):
        links = []
        for profile in queryset:
            token = AccessToken.create_for_user(
                user=profile.user,
                purpose=AccessToken.Purpose.PASSWORD_RESET,
                created_by=request.user,
            )
            links.append(build_access_url(request, token))
        if links:
            self.message_user(
                request, format_html("<pre>{}</pre>", "\n".join(links))
            )


@admin.register(PendingMemberProfile)
class PendingMemberProfileAdmin(admin.ModelAdmin):
    """Accounts that registered on the site but are not confirmed members yet."""

    list_display = (
        "display_name",
        "user",
        "telegram_handle",
        "contact_email",
        "terms_accepted",
        "created_at",
    )
    search_fields = (
        "display_name",
        "user__username",
        "telegram_handle",
        "contact_email",
    )
    readonly_fields = (
        "user",
        "terms_accepted_at",
        "created_at",
        "updated_at",
    )
    fields = (
        "user",
        "display_name",
        "telegram_handle",
        "contact_email",
        "is_member",
        "terms_accepted_at",
        "can_book_event_gear",
        "can_book_all_gear",
        "is_active_member",
        "notes",
        "created_at",
        "updated_at",
    )
    actions = ("approve_membership",)
    approve_membership = approve_membership

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(AccessToken)
class AccessTokenAdmin(admin.ModelAdmin):
    list_display = ("user", "purpose", "created_at", "expires_at", "used_at", "is_valid")
    list_filter = ("purpose", "used_at")
    search_fields = ("user__username", "token")
    readonly_fields = ("token", "created_at", "used_at")