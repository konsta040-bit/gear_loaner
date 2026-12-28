from django.db import IntegrityError, connection, transaction
from django.test import TestCase
from django.utils import timezone

from bookings.models import Booking, BookingLine
from bookings.services import (
    BookingOverlapError,
    cancel_booking,
    create_booking,
    intervals_overlap,
    update_booking_times,
)
from gear.models import GearUnit

from .base import make_member, make_unit, window


class IntervalTests(TestCase):
    def test_back_to_back_does_not_overlap(self):
        a = timezone.now()
        b = a + timezone.timedelta(hours=5)
        c = b
        d = b + timezone.timedelta(hours=5)
        self.assertFalse(intervals_overlap(a, b, c, d))

    def test_overlapping_windows(self):
        a = timezone.now()
        b = a + timezone.timedelta(hours=5)
        c = a + timezone.timedelta(hours=2)
        d = a + timezone.timedelta(hours=7)
        self.assertTrue(intervals_overlap(a, b, c, d))


class OverlapBookingTests(TestCase):
    def setUp(self):
        self.user, self.profile = make_member()
        self.unit = make_unit()
        self.pickup, self.return_at = window()

    def test_second_booking_on_same_unit_rejected(self):
        create_booking(
            user=self.user,
            member=self.profile,
            kind=Booking.Kind.INDIVIDUAL,
            pickup_at=self.pickup,
            return_at=self.return_at,
            gear_unit_ids=[self.unit.pk],
        )
        pickup2, return2 = window(30, 60)
        with self.assertRaises(BookingOverlapError):
            create_booking(
                user=self.user,
                member=self.profile,
                kind=Booking.Kind.INDIVIDUAL,
                pickup_at=pickup2,
                return_at=return2,
                gear_unit_ids=[self.unit.pk],
            )

    def test_back_to_back_bookings_allowed(self):
        pickup_a, return_a = window(24, 48)
        pickup_b, return_b = window(48, 72)
        create_booking(
            user=self.user,
            member=self.profile,
            kind=Booking.Kind.INDIVIDUAL,
            pickup_at=pickup_a,
            return_at=return_a,
            gear_unit_ids=[self.unit.pk],
        )
        booking_b = create_booking(
            user=self.user,
            member=self.profile,
            kind=Booking.Kind.INDIVIDUAL,
            pickup_at=pickup_b,
            return_at=return_b,
            gear_unit_ids=[self.unit.pk],
        )
        self.assertEqual(booking_b.lines.count(), 1)

    def test_cancelled_booking_frees_unit(self):
        booking = create_booking(
            user=self.user,
            member=self.profile,
            kind=Booking.Kind.INDIVIDUAL,
            pickup_at=self.pickup,
            return_at=self.return_at,
            gear_unit_ids=[self.unit.pk],
        )
        cancel_booking(booking)
        pickup2, return2 = window(30, 60)
        other = create_booking(
            user=self.user,
            member=self.profile,
            kind=Booking.Kind.INDIVIDUAL,
            pickup_at=pickup2,
            return_at=return2,
            gear_unit_ids=[self.unit.pk],
        )
        self.assertEqual(other.lines.count(), 1)

    def test_update_times_rechecks_overlaps(self):
        user2, profile2 = make_member("other")
        unit2 = make_unit("Canon 200D", number=1)
        pickup_a, return_a = window(24, 72)
        pickup_b, return_b = window(80, 100)
        booking_a = create_booking(
            user=self.user,
            member=self.profile,
            kind=Booking.Kind.INDIVIDUAL,
            pickup_at=pickup_a,
            return_at=return_a,
            gear_unit_ids=[unit2.pk],
        )
        create_booking(
            user=user2,
            member=profile2,
            kind=Booking.Kind.INDIVIDUAL,
            pickup_at=pickup_b,
            return_at=return_b,
            gear_unit_ids=[unit2.pk],
        )
        with self.assertRaises(BookingOverlapError):
            update_booking_times(
                booking_a,
                pickup_at=pickup_b,
                return_at=return_b + timezone.timedelta(hours=1),
            )


class PostgresExclusionTests(TestCase):
    """Database-level overlap enforcement (CI uses PostgreSQL)."""

    def test_exclusion_constraint_blocks_overlapping_lines(self):
        if connection.vendor != "postgresql":
            self.skipTest("PostgreSQL EXCLUDE constraint not available")
        user, profile = make_member("pg")
        unit = make_unit("PG body", number=1)
        pickup, return_at = window()
        booking_a = create_booking(
            user=user,
            member=profile,
            kind=Booking.Kind.INDIVIDUAL,
            pickup_at=pickup,
            return_at=return_at,
            gear_unit_ids=[unit.pk],
        )
        booking_b = Booking.objects.create(
            member=profile,
            booked_by=user,
            kind=Booking.Kind.INDIVIDUAL,
            pickup_at=pickup + timezone.timedelta(hours=1),
            return_at=return_at + timezone.timedelta(hours=1),
        )
        line = BookingLine(
            booking=booking_b,
            gear_unit=unit,
            pickup_at=booking_b.pickup_at,
            return_at=booking_b.return_at,
            counts_for_overlap=True,
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                line.save()
        booking_b.delete()
        booking_a.delete()