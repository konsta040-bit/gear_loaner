from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from bookings.forms import ceil_half_hour
from bookings.models import Booking
from bookings.services import (
    BookingError,
    cancel_booking,
    confirm_pickup_lines,
    create_booking,
    report_pickup_problem,
)
from gear.models import ConditionReport, GearUnit

from .base import make_member, make_unit, window


class PickupServiceTests(TestCase):
    def setUp(self):
        self.user, self.profile = make_member()
        self.unit = make_unit("Pickup cam", number=1)
        self.pickup, self.return_at = window()

    def test_confirm_pickup_marks_lines(self):
        booking = create_booking(
            user=self.user,
            member=self.profile,
            kind=Booking.Kind.INDIVIDUAL,
            pickup_at=self.pickup,
            return_at=self.return_at,
            gear_unit_ids=[self.unit.pk],
        )
        line = booking.lines.get()
        confirm_pickup_lines(
            booking, user=self.user, line_ids=[line.pk]
        )
        line.refresh_from_db()
        self.assertIsNotNone(line.picked_up_at)
        self.assertEqual(line.picked_up_by_id, self.user.pk)
        booking.refresh_from_db()
        self.assertTrue(booking.has_collected_units)

    def test_member_cannot_cancel_after_pickup(self):
        booking = create_booking(
            user=self.user,
            member=self.profile,
            kind=Booking.Kind.INDIVIDUAL,
            pickup_at=self.pickup,
            return_at=self.return_at,
            gear_unit_ids=[self.unit.pk],
        )
        line = booking.lines.get()
        confirm_pickup_lines(
            booking, user=self.user, line_ids=[line.pk]
        )
        with self.assertRaises(BookingError):
            cancel_booking(booking, user=self.user)

    def test_problem_report_creates_condition_report(self):
        booking = create_booking(
            user=self.user,
            member=self.profile,
            kind=Booking.Kind.INDIVIDUAL,
            pickup_at=self.pickup,
            return_at=self.return_at,
            gear_unit_ids=[self.unit.pk],
        )
        line = booking.lines.get()
        report_pickup_problem(
            line,
            user=self.user,
            title="Scratched lens",
            details="Front element",
        )
        self.assertEqual(
            ConditionReport.objects.filter(unit=self.unit).count(), 1
        )


class MemberBookingFlowTests(TestCase):
    def setUp(self):
        self.user, self.profile = make_member(event_gear=True)
        self.unit = make_unit("Flow cam", number=1)
        self.pickup, self.return_at = map(ceil_half_hour, window())
        self.client = Client()
        self.client.login(username="booker", password="pass")

    def _post_window(self):
        pickup = timezone.localtime(self.pickup)
        return_at = timezone.localtime(self.return_at)
        return self.client.post(
            reverse("bookings:start"),
            {
                "pickup_at_date": pickup.strftime("%Y-%m-%d"),
                "pickup_at_time": pickup.strftime("%H:%M"),
                "return_at_date": return_at.strftime("%Y-%m-%d"),
                "return_at_time": return_at.strftime("%H:%M"),
            },
        )

    def test_date_first_flow_creates_individual_booking(self):
        self.assertEqual(self._post_window().status_code, 302)
        avail = self.client.get(reverse("bookings:availability"))
        self.assertEqual(avail.status_code, 200)
        self.assertContains(avail, "Flow cam")
        self.client.post(
            reverse("bookings:availability"),
            {
                "action": "add",
                "model_id": str(self.unit.model_id),
                "tag": self.unit.tag,
            },
        )
        resp = self.client.post(
            reverse("bookings:availability"),
            {"action": "confirm", "notes": ""},
        )
        self.assertEqual(resp.status_code, 302)
        booking = Booking.objects.get()
        self.assertEqual(booking.lines.count(), 1)

    def test_detail_page_offers_free_unit_of_same_model_as_swap(self):
        spare = GearUnit.objects.create(
            model=self.unit.model, unit_number=2, tag=self.unit.tag
        )
        booking = create_booking(
            user=self.user,
            member=self.profile,
            kind=Booking.Kind.INDIVIDUAL,
            pickup_at=self.pickup,
            return_at=self.return_at,
            gear_unit_ids=[self.unit.pk],
        )
        resp = self.client.get(reverse("bookings:detail", args=[booking.pk]))
        self.assertContains(resp, f'<option value="{spare.pk}">')

    def test_sign_out_is_a_post_form(self):
        logout_url = reverse("members:logout")
        resp = self.client.get(reverse("home"))
        self.assertContains(resp, f'<form method="post" action="{logout_url}">')
        self.assertRedirects(self.client.post(logout_url), reverse("home"))

    def test_member_can_cancel_own_booking(self):
        booking = create_booking(
            user=self.user,
            member=self.profile,
            kind=Booking.Kind.INDIVIDUAL,
            pickup_at=self.pickup,
            return_at=self.return_at,
            gear_unit_ids=[self.unit.pk],
        )
        resp = self.client.post(reverse("bookings:cancel", args=[booking.pk]))
        self.assertEqual(resp.status_code, 302)
        booking.refresh_from_db()
        self.assertEqual(booking.status, Booking.Status.CANCELLED)