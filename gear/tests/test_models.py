from django.contrib import admin
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.utils import timezone

from gear.admin import (
    CategoryAdmin,
    ConditionReportAdmin,
    GearModelAdmin,
    GearUnitAdmin,
)
from gear.models import Category, ConditionReport, GearModel, GearUnit


class GearModelTests(TestCase):
    def setUp(self):
        self.category = Category.objects.create(name="Digital bodies")
        self.model = GearModel.objects.create(
            name="Canon 6D", category=self.category
        )
        self.event_loanable = GearUnit.objects.create(
            model=self.model, unit_number=1, tag=GearUnit.Tag.EVENT
        )
        self.event_broken = GearUnit.objects.create(
            model=self.model,
            unit_number=2,
            tag=GearUnit.Tag.EVENT,
            status=GearUnit.Status.OUT_OF_SERVICE,
        )
        self.non_event_loanable = GearUnit.objects.create(
            model=self.model, unit_number=3, tag=GearUnit.Tag.NON_EVENT
        )
        self.non_event_internal = GearUnit.objects.create(
            model=self.model,
            unit_number=4,
            tag=GearUnit.Tag.NON_EVENT,
            status=GearUnit.Status.NOT_LOANABLE,
        )

    def test_display_label_uses_model_name_and_number(self):
        self.assertEqual(str(self.event_loanable), "Canon 6D #1")
        self.assertEqual(self.non_event_loanable.display_label, "Canon 6D #3")

    def test_custom_label_overrides_number(self):
        unit = GearUnit.objects.create(
            model=self.model,
            unit_number=9,
            tag=GearUnit.Tag.EVENT,
            label="Canon 6D #9 (scratched top plate)",
        )
        self.assertEqual(str(unit), "Canon 6D #9 (scratched top plate)")

    def test_unit_number_unique_per_model(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                GearUnit.objects.create(
                    model=self.model, unit_number=1, tag=GearUnit.Tag.NON_EVENT
                )

    def test_same_number_allowed_on_different_models(self):
        other = GearModel.objects.create(
            name="Canon 200D", category=self.category
        )
        unit = GearUnit.objects.create(
            model=other, unit_number=1, tag=GearUnit.Tag.NON_EVENT
        )
        self.assertEqual(str(unit), "Canon 200D #1")

    def test_loanable_and_event_querysets(self):
        self.assertEqual(GearUnit.objects.loanable().count(), 2)
        self.assertEqual(GearUnit.objects.event_gear().count(), 2)
        self.assertEqual(GearUnit.objects.non_event_gear().count(), 2)
        self.assertEqual(
            GearUnit.objects.loanable().event_gear().count(), 1
        )

    def test_model_counts(self):
        self.assertEqual(self.model.unit_count, 4)
        self.assertEqual(self.model.loanable_count, 2)
        self.assertEqual(self.model.event_loanable_count, 1)

    def test_is_loanable_property(self):
        self.assertTrue(self.event_loanable.is_loanable)
        self.assertFalse(self.event_broken.is_loanable)
        self.assertFalse(self.non_event_internal.is_loanable)
        self.assertTrue(self.event_loanable.is_event_gear)
        self.assertFalse(self.non_event_loanable.is_event_gear)

    def test_retired_unit_keeps_history_rows(self):
        report = ConditionReport.objects.create(
            unit=self.event_broken, title="Shutter error"
        )
        self.event_broken.status = GearUnit.Status.RETIRED
        self.event_broken.save()
        self.assertTrue(
            ConditionReport.objects.filter(pk=report.pk).exists()
        )


class ConditionReportTests(TestCase):
    def setUp(self):
        category = Category.objects.create(name="Lighting")
        model = GearModel.objects.create(
            name="Godox AD200 Pro", category=category
        )
        self.unit = GearUnit.objects.create(
            model=model, unit_number=1, tag=GearUnit.Tag.EVENT
        )

    def test_resolved_at_set_and_cleared(self):
        report = ConditionReport.objects.create(
            unit=self.unit, title="Cracked diffuser"
        )
        self.assertIsNone(report.resolved_at)

        report.resolved = True
        report.save()
        self.assertIsNotNone(report.resolved_at)
        self.assertLessEqual(report.resolved_at, timezone.now())

        report.resolved = False
        report.save()
        self.assertIsNone(report.resolved_at)


class AdminRegistrationTests(TestCase):
    def test_models_registered(self):
        self.assertTrue(admin.site.is_registered(Category))
        self.assertTrue(admin.site.is_registered(GearModel))
        self.assertTrue(admin.site.is_registered(GearUnit))
        self.assertTrue(admin.site.is_registered(ConditionReport))

    def test_admin_classes(self):
        self.assertIs(type(admin.site._registry[Category]), CategoryAdmin)
        self.assertIs(type(admin.site._registry[GearModel]), GearModelAdmin)
        self.assertIs(type(admin.site._registry[GearUnit]), GearUnitAdmin)
        self.assertIs(
            type(admin.site._registry[ConditionReport]), ConditionReportAdmin
        )
