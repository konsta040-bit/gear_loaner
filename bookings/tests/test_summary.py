import csv
import io
from datetime import date, datetime, time, timedelta
from urllib.parse import parse_qs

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
from bookings.summary import week_start_for
from bookings.tests.base import make_member, make_unit, window
from gear.models import ConditionReport, GearUnit


def _dt_param(dt):
    return timezone.localtime(dt).strftime("%Y-%m-%dT%H:%M")


def _day_window(monday, first, last):
    """10:00 on day offset ``first`` to 18:00 on day offset ``last``."""
    return tuple(
        timezone.make_aware(datetime.combine(monday + timedelta(days=day), time(hour)))
        for day, hour in ((first, 10), (last, 18))
    )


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

    def _book_bob(self, name, pickup, ret):
        unit = make_unit(name, tag=GearUnit.Tag.NON_EVENT, number=1)
        return create_booking(
            user=self.bob_user,
            member=self.bob,
            kind=Booking.Kind.INDIVIDUAL,
            pickup_at=pickup,
            return_at=ret,
            gear_unit_ids=[unit.pk],
        )

    def _week(self, monday, **params):
        return self.client.get(
            reverse("bookings:summary"), {"week": monday.isoformat(), **params}
        )

    def test_default_view_is_current_week_with_navigation(self):
        monday = week_start_for(timezone.localdate())
        resp = self.client.get(reverse("bookings:summary"))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(
            [day.date for day in resp.context["week_days"]],
            [monday + timedelta(days=i) for i in range(7)],
        )
        self.assertContains(resp, f"?week={monday - timedelta(days=7)}")
        self.assertContains(resp, f"?week={monday + timedelta(days=7)}")
        self.assertContains(resp, "This week")

    def test_week_header_and_any_day_snaps_to_monday(self):
        resp = self._week(date(2026, 12, 31))
        self.assertContains(resp, "Week 53 · Mon 28 Dec 2026 – Sun 3 Jan 2027")

    def test_invalid_week_falls_back_to_current_week(self):
        monday = week_start_for(timezone.localdate())
        for raw in ("nonsense", "2026-13-45", "0001-01-01", "9999-12-31"):
            with self.subTest(raw=raw):
                resp = self.client.get(reverse("bookings:summary"), {"week": raw})
                self.assertEqual(resp.status_code, 200)
                self.assertEqual(resp.context["week_start"], monday)

    def test_week_navigation_shows_only_that_weeks_bookings(self):
        monday = week_start_for(timezone.localdate()) + timedelta(days=21)
        self._book_bob("Lens", *_day_window(monday, 1, 2))
        self._book_bob("Gimbal", *_day_window(monday, 8, 9))

        resp = self._week(monday)
        self.assertContains(resp, "Lens #1")
        self.assertNotContains(resp, "Gimbal #1")

        resp = self._week(monday + timedelta(days=7))
        self.assertContains(resp, "Gimbal #1")
        self.assertNotContains(resp, "Lens #1")

    def test_week_calendar_shows_telegram_handle_after_member_name(self):
        monday = week_start_for(timezone.localdate()) + timedelta(days=21)
        self.bob.telegram_handle = "@bob_tt"
        self.bob.save(update_fields=["telegram_handle"])
        self.alice.telegram_handle = "alice_tt"
        self.alice.save(update_fields=["telegram_handle"])
        self._book_bob("Lens", *_day_window(monday, 1, 2))
        group_pickup, group_return = _day_window(monday, 4, 5)
        create_booking(
            user=self.alice_user,
            member=self.alice,
            kind=Booking.Kind.EVENT_GEAR,
            pickup_at=group_pickup,
            return_at=group_return,
        )

        resp = self._week(monday)
        self.assertContains(resp, "bob @bob_tt")
        self.assertContains(resp, "alice @alice_tt")

    def test_multi_day_booking_spans_columns_as_one_bar(self):
        monday = week_start_for(timezone.localdate()) + timedelta(days=21)
        # Wednesday to the following Tuesday.
        booking = self._book_bob("Lens", *_day_window(monday, 2, 8))

        def bar_for_booking(resp):
            for lane in resp.context["week_lanes"]:
                for bar in lane:
                    if bar.entry.booking == booking:
                        return bar
            return None

        week_one = bar_for_booking(self._week(monday))
        self.assertIsNotNone(week_one)
        self.assertEqual(week_one.col_start, 2)
        self.assertEqual(week_one.col_end, 7)
        self.assertTrue(week_one.continues_into_next_week)

        week_two = bar_for_booking(self._week(monday + timedelta(days=7)))
        self.assertIsNotNone(week_two)
        self.assertEqual(week_two.col_start, 0)
        self.assertEqual(week_two.col_end, 2)
        self.assertTrue(week_two.continues_from_prior_week)

    def test_return_at_midnight_does_not_spill_into_next_day(self):
        monday = week_start_for(timezone.localdate()) + timedelta(days=21)
        pickup, _ = _day_window(monday, 0, 0)
        midnight = timezone.make_aware(
            datetime.combine(monday + timedelta(days=1), time.min)
        )
        booking = self._book_bob("Lens", pickup, midnight)
        bars = [
            bar
            for lane in self._week(monday).context["week_lanes"]
            for bar in lane
            if bar.entry.booking == booking
        ]
        self.assertEqual(len(bars), 1)
        self.assertEqual((bars[0].col_start, bars[0].col_end), (0, 1))

    def test_week_links_preserve_filters_and_filters_apply(self):
        monday = week_start_for(timezone.localdate()) + timedelta(days=21)
        self._book_bob("Lens", *_day_window(monday, 1, 2))
        resp = self._week(
            monday,
            tag=GearUnit.Tag.NON_EVENT,
            pickup_status="not_collected",
            start_at="",
        )
        self.assertContains(resp, "Lens #1")
        for key in ("prev_week_query", "this_week_query", "next_week_query"):
            query = parse_qs(resp.context[key])
            self.assertEqual(query["tag"], [GearUnit.Tag.NON_EVENT])
            self.assertEqual(query["pickup_status"], ["not_collected"])
            self.assertNotIn("start_at", query)

        resp = self._week(monday, tag=GearUnit.Tag.EVENT)
        self.assertNotContains(resp, "Lens #1")

        resp = self._week(monday, group_by="gear")
        self.assertContains(resp, "Lens #1")

    def test_week_links_only_to_bookings_the_member_can_open(self):
        monday = week_start_for(timezone.localdate()) + timedelta(days=21)
        booking = self._book_bob("Lens", *_day_window(monday, 1, 2))
        detail_url = reverse("bookings:detail", args=[booking.pk])
        self.assertNotContains(self._week(monday), detail_url)
        self.client.force_login(self.bob_user)
        self.assertContains(self._week(monday), detail_url)

    def test_week_applies_to_print_and_csv(self):
        monday = week_start_for(timezone.localdate()) + timedelta(days=21)
        self._book_bob("Lens", *_day_window(monday, 1, 2))
        self._book_bob("Gimbal", *_day_window(monday, 8, 9))
        for name in ("summary_print", "summary_csv"):
            with self.subTest(view=name):
                resp = self.client.get(
                    reverse(f"bookings:{name}"), {"week": monday.isoformat()}
                )
                self.assertContains(resp, "Lens #1")
                self.assertNotContains(resp, "Gimbal #1")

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
