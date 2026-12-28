from django.test import TestCase
from django.utils import timezone

from bookings.models import Booking, BookingLine
from bookings.services import create_booking
from gear.models import GearUnit

from .base import make_member, make_unit, window


class GroupBookingTests(TestCase):
    def setUp(self):
        self.user, self.profile = make_member(event_gear=True, all_gear=True)
        self.event_a = make_unit("Event cam A", number=1, tag=GearUnit.Tag.EVENT)
        self.event_b = make_unit("Event cam B", number=1, tag=GearUnit.Tag.EVENT)
        self.non_event = make_unit(
            "Day lens", number=1, tag=GearUnit.Tag.NON_EVENT
        )
        self.pickup, self.return_at = window()

    def test_event_gear_booking_includes_all_free_event_units(self):
        booking = create_booking(
            user=self.user,
            member=self.profile,
            kind=Booking.Kind.EVENT_GEAR,
            pickup_at=self.pickup,
            return_at=self.return_at,
        )
        ids = set(booking.lines.values_list("gear_unit_id", flat=True))
        self.assertEqual(ids, {self.event_a.pk, self.event_b.pk})

    def test_all_gear_booking_includes_every_loanable_unit(self):
        booking = create_booking(
            user=self.user,
            member=self.profile,
            kind=Booking.Kind.ALL_GEAR,
            pickup_at=self.pickup,
            return_at=self.return_at,
        )
        ids = set(booking.lines.values_list("gear_unit_id", flat=True))
        self.assertEqual(
            ids, {self.event_a.pk, self.event_b.pk, self.non_event.pk}
        )

    def test_new_loanable_unit_joins_upcoming_group_bookings(self):
        booking = create_booking(
            user=self.user,
            member=self.profile,
            kind=Booking.Kind.ALL_GEAR,
            pickup_at=self.pickup,
            return_at=self.return_at,
        )
        extra = make_unit("Fresh body", number=1, tag=GearUnit.Tag.NON_EVENT)
        booking.refresh_from_db()
        self.assertIn(
            extra.pk, booking.lines.values_list("gear_unit_id", flat=True)
        )

    def test_new_event_unit_joins_event_but_not_past_pickup_bookings(self):
        event_booking = create_booking(
            user=self.user,
            member=self.profile,
            kind=Booking.Kind.EVENT_GEAR,
            pickup_at=self.pickup,
            return_at=self.return_at,
        )
        past_pickup = timezone.now() - timezone.timedelta(hours=1)
        past_return = timezone.now() + timezone.timedelta(hours=5)
        past_booking = Booking.objects.create(
            member=self.profile,
            booked_by=self.user,
            kind=Booking.Kind.EVENT_GEAR,
            pickup_at=past_pickup,
            return_at=past_return,
        )
        BookingLine.objects.create(
            booking=past_booking,
            gear_unit=self.event_a,
            pickup_at=past_pickup,
            return_at=past_return,
            counts_for_overlap=True,
        )
        new_event = make_unit("New event", number=1, tag=GearUnit.Tag.EVENT)
        event_booking.refresh_from_db()
        self.assertIn(
            new_event.pk,
            event_booking.lines.values_list("gear_unit_id", flat=True),
        )
        past_booking.refresh_from_db()
        self.assertNotIn(
            new_event.pk,
            past_booking.lines.values_list("gear_unit_id", flat=True),
        )

    def test_retag_removes_unit_from_event_booking(self):
        booking = create_booking(
            user=self.user,
            member=self.profile,
            kind=Booking.Kind.EVENT_GEAR,
            pickup_at=self.pickup,
            return_at=self.return_at,
        )
        self.assertIn(self.event_a.pk, booking.lines.values_list("gear_unit_id", flat=True))
        self.event_a.tag = GearUnit.Tag.NON_EVENT
        self.event_a.save()
        booking.refresh_from_db()
        self.assertNotIn(
            self.event_a.pk, booking.lines.values_list("gear_unit_id", flat=True)
        )

    def test_partial_event_booking_when_one_unit_taken(self):
        user2, profile2 = make_member("busy", event_gear=True)
        pickup, return_at = window(24, 48)
        create_booking(
            user=user2,
            member=profile2,
            kind=Booking.Kind.INDIVIDUAL,
            pickup_at=pickup,
            return_at=return_at,
            gear_unit_ids=[self.event_a.pk],
        )
        booking = create_booking(
            user=self.user,
            member=self.profile,
            kind=Booking.Kind.EVENT_GEAR,
            pickup_at=self.pickup,
            return_at=self.return_at,
        )
        ids = list(booking.lines.values_list("gear_unit_id", flat=True))
        self.assertEqual(ids, [self.event_b.pk])