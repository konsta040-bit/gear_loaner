import csv
import io

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from bookings.models import Booking
from bookings.services import (
    cancel_booking,
    confirm_pickup_lines,
    create_booking,
    report_pickup_problem,
)
from bookings.tests.base import make_member, make_unit, window
from gear.models import ConditionReport, GearUnit


def _dt_param(dt):
    return timezone.localtime(dt).strftime("%Y-%m-%dT%H:%M")


class SummaryAndHistoryTests(TestCase):
    def setUp(self):
        self.alice_user, self.alice = make_member("alice", event_gear=True)
        self.bob_user, self.bob = make_member("bob")
        self.unit_event = make_unit("Canon R6", tag=GearUnit.Tag.EVENT, number=1)
        self.unit_non_event = make_unit(
            "Tripod", tag=GearUnit.Tag.NON_EVENT, number=1
        )
        self.start, self.end = window(12, 36)

        self.booking_alice = create_booking(
            user=self.alice_user,
            member=self.alice,
            kind=Booking.Kind.INDIVIDUAL,
            pickup_at=self.start,
            return_at=self.end,
            gear_unit_ids=[self.unit_event.pk],
            notes="Spring gala",
        )
        self.booking_bob = create_booking(
            user=self.bob_user,
            member=self.bob,
            kind=Booking.Kind.INDIVIDUAL,
            pickup_at=self.start,
            return_at=self.end,
            gear_unit_ids=[self.unit_non_event.pk],
        )
        self.line_alice = self.booking_alice.lines.get()
        confirm_pickup_lines(
            self.booking_alice,
            user=self.alice_user,
            line_ids=[self.line_alice.pk],
        )
        self.client.force_login(self.alice_user)

    def test_summary_shows_active_overlapping_and_excludes_cancelled(self):
        cancelled_unit = make_unit("Flash", tag=GearUnit.Tag.EVENT, number=2)
        cancelled = create_booking(
            user=self.bob_user,
            member=self.bob,
            kind=Booking.Kind.INDIVIDUAL,
            pickup_at=self.start,
            return_at=self.end,
            gear_unit_ids=[cancelled_unit.pk],
        )
        cancel_booking(cancelled, user=self.bob_user)

        resp = self.client.get(
            reverse("bookings:summary"),
            {
                "start_at": _dt_param(self.start - timezone.timedelta(hours=1)),
                "end_at": _dt_param(self.end + timezone.timedelta(hours=1)),
            },
        )
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Canon R6 #1")
        self.assertContains(resp, "Tripod #1")
        self.assertNotContains(resp, "Flash #2")
        self.assertContains(resp, "Picked up")
        self.assertContains(resp, "Booked (not collected)")

    def test_summary_group_by_gear_and_filters(self):
        params = {
            "start_at": _dt_param(self.start - timezone.timedelta(hours=1)),
            "end_at": _dt_param(self.end + timezone.timedelta(hours=1)),
            "group_by": "gear",
            "tag": GearUnit.Tag.EVENT,
            "pickup_status": "picked_up",
            "category": str(self.unit_event.model.category_id),
        }
        resp = self.client.get(reverse("bookings:summary"), params)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Canon R6 #1")
        self.assertNotContains(resp, "Tripod #1")
        self.assertEqual(len(resp.context["groups"]), 1)
        self.assertEqual(resp.context["groups"][0].unit, self.unit_event)

    def test_summary_filter_not_collected(self):
        resp = self.client.get(
            reverse("bookings:summary"),
            {
                "start_at": _dt_param(self.start - timezone.timedelta(hours=1)),
                "end_at": _dt_param(self.end + timezone.timedelta(hours=1)),
                "pickup_status": "not_collected",
            },
        )
        self.assertEqual(resp.status_code, 200)
        self.assertNotContains(resp, "Canon R6 #1")
        self.assertContains(resp, "Tripod #1")

    def test_summary_print_view(self):
        resp = self.client.get(
            reverse("bookings:summary_print"),
            {
                "start_at": _dt_param(self.start - timezone.timedelta(hours=1)),
                "end_at": _dt_param(self.end + timezone.timedelta(hours=1)),
            },
        )
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "TT-kamerat gear summary")
        self.assertContains(resp, "Canon R6 #1")
        self.assertContains(resp, "Tripod #1")

    def test_summary_csv_export(self):
        resp = self.client.get(
            reverse("bookings:summary_csv"),
            {
                "start_at": _dt_param(self.start - timezone.timedelta(hours=1)),
                "end_at": _dt_param(self.end + timezone.timedelta(hours=1)),
                "pickup_status": "picked_up",
            },
        )
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp["Content-Type"].startswith("text/csv"))
        self.assertIn("attachment; filename=", resp["Content-Disposition"])
        rows = list(csv.reader(io.StringIO(resp.content.decode("utf-8"))))
        self.assertEqual(rows[0][0], "Member")
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[1][0], "alice")
        self.assertEqual(rows[1][2], "Canon R6 #1")
        self.assertEqual(rows[1][9], "Picked up")

    def test_unit_history_shows_bookings_pickups_and_condition_reports(self):
        report_pickup_problem(
            self.line_alice,
            user=self.alice_user,
            title="Loose lens cap",
            details="Slightly cracked on the rim.",
            severity=ConditionReport.Severity.MINOR,
        )
        resp = self.client.get(
            reverse("bookings:unit_history", args=[self.unit_event.pk])
        )
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Canon R6 #1")
        self.assertContains(resp, "alice")
        self.assertContains(resp, "Picked up")
        self.assertContains(resp, "Loose lens cap")
        self.assertContains(resp, "Slightly cracked on the rim.")
