from datetime import datetime, timedelta, timezone as dt_timezone

from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import timezone

from bookings.forms import (
    DateTimeWindowForm,
    EditBookingForm,
    ceil_half_hour,
    floor_half_hour,
    is_half_hour,
)
from bookings.models import Booking
from bookings.services import (
    ModelAvailability,
    booking_order_key,
    category_booking_priority,
    confirm_pickup_lines,
    create_booking,
    nest_battery_rows_under_bodies,
)
from gear.models import Category, GearModel, GearUnit

from .base import make_member, window


def time_data(pickup_time="10:00", return_time="12:30"):
    day = (timezone.localtime() + timedelta(days=7)).strftime("%Y-%m-%d")
    return {
        "pickup_at_date": day,
        "pickup_at_time": pickup_time,
        "return_at_date": day,
        "return_at_time": return_time,
    }


class CategoryBookingOrderTests(SimpleTestCase):
    def test_category_priority_tiers(self):
        self.assertEqual(category_booking_priority("Digital bodies"), 0)
        self.assertEqual(category_booking_priority("Bodies"), 0)
        self.assertEqual(category_booking_priority("Lenses - zooms"), 1)
        self.assertEqual(category_booking_priority("Lenses - primes"), 1)
        self.assertEqual(category_booking_priority("Bags"), 2)
        self.assertEqual(category_booking_priority("Lighting"), 2)

    def test_booking_order_puts_bodies_and_lenses_before_bags(self):
        order = [
            category_booking_priority("Bags"),
            category_booking_priority("Digital bodies"),
            category_booking_priority("Lenses - zooms"),
            category_booking_priority("Lighting"),
        ]
        self.assertEqual(order, [2, 0, 1, 2])


class CategoryBookingOrderIntegrationTests(TestCase):
    def test_sorted_units_list_bodies_then_lenses_then_other(self):
        event = GearUnit.Tag.EVENT
        bodies = Category.objects.create(name="Digital bodies")
        lenses = Category.objects.create(name="Lenses - zooms")
        bags = Category.objects.create(name="Bags")
        body_model = GearModel.objects.create(name="Canon R6", category=bodies)
        lens_model = GearModel.objects.create(name="24-70", category=lenses)
        bag_model = GearModel.objects.create(name="Backpack", category=bags)
        units = [
            GearUnit.objects.create(model=bag_model, unit_number=1, tag=event),
            GearUnit.objects.create(model=body_model, unit_number=1, tag=event),
            GearUnit.objects.create(model=lens_model, unit_number=1, tag=event),
        ]
        ordered = sorted(units, key=booking_order_key)
        self.assertEqual(
            [u.model.category.name for u in ordered],
            ["Digital bodies", "Lenses - zooms", "Bags"],
        )


class NestBatteryAvailabilityTests(SimpleTestCase):
    def _row(self, name, tag, *, model_id, category="Digital bodies"):
        return ModelAvailability(
            model_id=model_id,
            model_name=name,
            category_name=category,
            tag=tag,
            tag_label=(
                "EVENT GEAR" if tag == GearUnit.Tag.EVENT else "NON-EVENT GEAR"
            ),
            total_loanable=2,
            free_count=2,
            free_units=[],
            taken=[],
        )

    def test_nests_matching_battery_under_body_same_tag(self):
        body = self._row("Canon 6D", GearUnit.Tag.EVENT, model_id=10)
        battery = self._row(
            "LP-E6 battery", GearUnit.Tag.EVENT, model_id=20, category="Other"
        )
        display = nest_battery_rows_under_bodies([body, battery])
        self.assertEqual([r.model_name for r in display], ["Canon 6D"])
        self.assertEqual(display[0].nested_rows[0].model_name, "LP-E6 battery")

    def test_battery_not_duplicated_at_top_level(self):
        rows = [
            self._row("Canon 200D", GearUnit.Tag.NON_EVENT, model_id=1),
            self._row(
                "LP-E17 battery",
                GearUnit.Tag.NON_EVENT,
                model_id=2,
                category="Other",
            ),
        ]
        display = nest_battery_rows_under_bodies(rows)
        top_names = [r.model_name for r in display]
        self.assertEqual(top_names, ["Canon 200D"])
        self.assertIn("LP-E17 battery", [n.model_name for n in display[0].nested_rows])


class HalfHourFormTests(SimpleTestCase):
    def test_accepts_hour_and_half_hour(self):
        for form_class in (DateTimeWindowForm, EditBookingForm):
            for pickup, ret in (("10:00", "10:30"), ("10:30", "11:00")):
                with self.subTest(form=form_class.__name__, pickup=pickup):
                    form = form_class(time_data(pickup, ret))
                    self.assertTrue(form.is_valid(), form.errors)
                    cleaned = timezone.localtime(form.cleaned_data["pickup_at"])
                    self.assertEqual(cleaned.strftime("%H:%M"), pickup)

    def test_rejects_other_times(self):
        for form_class in (DateTimeWindowForm, EditBookingForm):
            for bad in ("10:15", "10:01", "10:30:15"):
                with self.subTest(form=form_class.__name__, time=bad):
                    form = form_class(time_data(bad, bad))
                    self.assertTrue(form.has_error("pickup_at", "not_half_hour"))
                    self.assertTrue(form.has_error("return_at", "not_half_hour"))

    def test_missing_time_is_an_error(self):
        form = DateTimeWindowForm(time_data(pickup_time=""))
        self.assertTrue(form.has_error("pickup_at", "invalid"))

    def test_time_list_only_offers_half_hours(self):
        html = str(DateTimeWindowForm()["pickup_at"])
        self.assertEqual(html.count("<option"), 49)  # 48 times + placeholder
        self.assertIn('value="10:30"', html)
        self.assertNotIn('value="10:15"', html)

    def test_rounding(self):
        at = datetime(2030, 1, 1, 10, 15, 20, tzinfo=dt_timezone.utc)
        self.assertEqual(floor_half_hour(at), at.replace(minute=0, second=0))
        self.assertEqual(ceil_half_hour(at), at.replace(minute=30, second=0))
        aligned = at.replace(minute=30, second=0)
        self.assertEqual(floor_half_hour(aligned), aligned)
        self.assertEqual(ceil_half_hour(aligned), aligned)


class BookingPagesTests(TestCase):
    def setUp(self):
        self.user, self.profile = make_member(event_gear=True, all_gear=True)
        self.client.force_login(self.user)

        event, non_event = GearUnit.Tag.EVENT, GearUnit.Tag.NON_EVENT
        lenses = Category.objects.create(name="Lenses")
        cameras = Category.objects.create(name="Cameras")
        self.zoom = GearModel.objects.create(name="Zoom lens", category=lenses)
        self.nikon = GearModel.objects.create(name="Nikon Z6", category=cameras)
        self.canon = GearModel.objects.create(name="Canon 6D", category=cameras)
        # Canon 6D has units in both tags; #10 must sort after #2.
        for model, number, tag in (
            (self.zoom, 1, event),
            (self.canon, 1, non_event),
            (self.canon, 10, event),
            (self.nikon, 1, event),
            (self.canon, 2, event),
        ):
            GearUnit.objects.create(model=model, unit_number=number, tag=tag)
        self.expected = [
            ("Lenses", "event", "Zoom lens", 1),
            ("Cameras", "event", "Canon 6D", 2),
            ("Cameras", "event", "Canon 6D", 10),
            ("Cameras", "event", "Nikon Z6", 1),
            ("Cameras", "non_event", "Canon 6D", 1),
        ]
        self.expected_by_model = [
            ("Lenses", "event", "Zoom lens", 1),
            ("Cameras", "event", "Canon 6D", 2),
            ("Cameras", "event", "Nikon Z6", 1),
            ("Cameras", "non_event", "Canon 6D", 1),
        ]

    def describe(self, units):
        return [
            (u.model.category.name, u.tag, u.model.name, u.unit_number)
            for u in units
        ]

    def assert_in_order(self, response, *texts):
        html = response.content.decode()
        position = 0
        for text in texts:
            found = html.find(text, position)
            self.assertNotEqual(found, -1, f"{text!r} missing or out of order")
            position = found + len(text)

    def choose_times(self):
        self.assertRedirects(
            self.client.post(reverse("bookings:start"), time_data()),
            reverse("bookings:availability"),
        )

    def make_booking(self, unit):
        pickup, return_at = window()
        return create_booking(
            user=self.user,
            member=self.profile,
            kind=Booking.Kind.INDIVIDUAL,
            pickup_at=pickup.replace(minute=15, second=0, microsecond=0),
            return_at=return_at.replace(minute=15, second=0, microsecond=0),
            gear_unit_ids=[unit.pk],
        )

    def test_start_page_defaults_to_half_hours(self):
        form = self.client.get(reverse("bookings:start")).context["form"]
        for name in ("pickup_at", "return_at"):
            self.assertTrue(is_half_hour(datetime.fromisoformat(form.initial[name])))

    def test_start_page_rejects_quarter_hour(self):
        response = self.client.post(
            reverse("bookings:start"), time_data(pickup_time="10:15")
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "on the hour or half hour")

    def test_availability_table_order_and_book_buttons(self):
        self.choose_times()
        response = self.client.get(reverse("bookings:availability"))
        self.assertNotContains(response, "gear_unit_ids")
        self.assertContains(response, "Book")
        self.assert_in_order(
            response,
            "<h2>Lenses</h2>",
            "<h3>EVENT GEAR</h3>",
            "Zoom lens",
            "<h2>Cameras</h2>",
            "<h3>EVENT GEAR</h3>",
            "Canon 6D",
            "Nikon Z6",
            "<h3>NON-EVENT GEAR</h3>",
            "Canon 6D",
        )

    def test_book_row_adds_unit_to_cart(self):
        self.choose_times()
        nikon = GearUnit.objects.get(model=self.nikon)
        response = self.client.post(
            reverse("bookings:availability"),
            {
                "action": "add",
                "model_id": str(self.nikon.pk),
                "tag": GearUnit.Tag.EVENT,
            },
        )
        self.assertRedirects(response, reverse("bookings:availability"))
        follow = self.client.get(reverse("bookings:availability"))
        self.assertContains(follow, nikon.display_label)
        self.assertIn(nikon.pk, self.client.session.get("booking_cart", []))

    def test_availability_page_order(self):
        self.choose_times()
        response = self.client.get(reverse("bookings:availability"))
        self.assertEqual(
            [
                (row.category_name, row.tag, row.model_name, row.total_loanable)
                for row in response.context["by_model"]
            ],
            [
                ("Lenses", "event", "Zoom lens", 1),
                ("Cameras", "event", "Canon 6D", 2),
                ("Cameras", "event", "Nikon Z6", 1),
                ("Cameras", "non_event", "Canon 6D", 1),
            ],
        )
        self.assertContains(response, "Book")

    def test_group_page_order(self):
        self.choose_times()
        response = self.client.get(
            reverse("bookings:create_group", args=["all_gear"])
        )
        self.assertEqual(
            self.describe(response.context["free_units"]), self.expected
        )
        self.assert_in_order(
            response, "<h3>Lenses</h3>", "Zoom lens #1",
            "<h3>Cameras</h3>", "Canon 6D #2", "Canon 6D #10",
            "Nikon Z6 #1", "<h4>NON-EVENT GEAR</h4>", "Canon 6D #1",
        )

    def test_edit_page_widens_old_times_and_keeps_order(self):
        unit = GearUnit.objects.get(model=self.nikon)
        booking = self.make_booking(unit)
        response = self.client.get(reverse("bookings:edit", args=[booking.pk]))
        self.assertEqual(
            [
                (row.category_name, row.tag, row.model_name, row.total_loanable)
                for row in response.context["by_model"]
            ],
            self.expected_by_model,
        )
        self.assertIn(unit.pk, [u.pk for u in response.context["cart_units"]])
        initial = response.context["form"].initial
        self.assertTrue(initial["pickup_at"].endswith(":00"))
        self.assertTrue(initial["return_at"].endswith(":30"))

    def test_edit_page_keeps_collected_unit_that_left_service(self):
        unit = GearUnit.objects.get(model=self.nikon)
        booking = self.make_booking(unit)
        confirm_pickup_lines(
            booking, user=self.user, line_ids=[booking.lines.get().pk]
        )
        GearUnit.objects.filter(pk=unit.pk).update(
            status=GearUnit.Status.OUT_OF_SERVICE
        )
        response = self.client.get(reverse("bookings:edit", args=[booking.pk]))
        self.assertEqual(
            [
                (row.category_name, row.tag, row.model_name, row.total_loanable)
                for row in response.context["by_model"]
            ],
            self.expected_by_model,
        )
        self.assertContains(response, "(picked up)", count=1)

    def test_edit_saves_half_hour_and_rejects_quarter_hour(self):
        unit = GearUnit.objects.get(model=self.nikon)
        booking = self.make_booking(unit)
        url = reverse("bookings:edit", args=[booking.pk])
        self.client.get(url)

        rejected = self.client.post(url, time_data("10:15"))
        self.assertEqual(rejected.status_code, 200)
        self.assertTrue(
            rejected.context["form"].has_error("pickup_at", "not_half_hour")
        )

        saved = self.client.post(url, time_data("10:30"))
        self.assertEqual(saved.status_code, 302)
        booking.refresh_from_db()
        self.assertEqual(
            timezone.localtime(booking.pickup_at).strftime("%H:%M"), "10:30"
        )
