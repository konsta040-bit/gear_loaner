import os
import tempfile
from io import StringIO

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from gear.models import Category, GearModel, GearUnit

HEADER = "category,model_name,unit_number,tag,status,serial_number,condition_notes\n"


class ImportGearTests(TestCase):
    def write_csv(self, content):
        fd, path = tempfile.mkstemp(suffix=".csv")
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            handle.write(content)
        self.addCleanup(os.unlink, path)
        return path

    def run_import(self, path, *extra):
        out = StringIO()
        call_command("import_gear", path, *extra, stdout=out)
        return out.getvalue()

    def test_import_creates_category_model_and_units(self):
        path = self.write_csv(
            HEADER
            + "Bodies,Canon 6D,1,EVENT GEAR,,,\n"
            + "Bodies,Canon 6D,2,event gear,,,\n"
            + "Bodies,Canon 6D,3,non-event,,,\n"
            + "Lighting,Godox AD200 Pro,1,EVENT GEAR,out of service,,Cracked mount\n"
        )
        output = self.run_import(path)

        self.assertIn("4 unit(s) created", output)
        self.assertEqual(Category.objects.count(), 2)
        self.assertEqual(GearModel.objects.count(), 2)
        self.assertEqual(GearUnit.objects.count(), 4)
        broken = GearUnit.objects.get(model__name="Godox AD200 Pro")
        self.assertEqual(broken.status, GearUnit.Status.OUT_OF_SERVICE)
        self.assertEqual(broken.condition_notes, "Cracked mount")
        canon = GearUnit.objects.filter(model__name="Canon 6D").order_by("unit_number")
        self.assertEqual(
            [u.tag for u in canon],
            [GearUnit.Tag.EVENT, GearUnit.Tag.EVENT, GearUnit.Tag.NON_EVENT],
        )

    def test_blank_unit_numbers_auto_assigned_after_existing_max(self):
        category = Category.objects.create(name="Bodies")
        model = GearModel.objects.create(name="Canon 6D", category=category)
        GearUnit.objects.create(
            model=model, unit_number=5, tag=GearUnit.Tag.EVENT
        )

        path = self.write_csv(
            HEADER
            + "Bodies,Canon 6D,,EVENT GEAR,,,\n"
            + "Bodies,Canon 6D,,NON-EVENT GEAR,,,\n"
        )
        self.run_import(path)

        numbers = sorted(
            GearUnit.objects.filter(model=model).values_list(
                "unit_number", flat=True
            )
        )
        self.assertEqual(numbers, [5, 6, 7])

    def test_dry_run_saves_nothing(self):
        path = self.write_csv(HEADER + "Bodies,Canon 6D,1,EVENT GEAR,,,\n")
        output = self.run_import(path, "--dry-run")

        self.assertIn("Dry run", output)
        self.assertEqual(GearUnit.objects.count(), 0)
        self.assertEqual(Category.objects.count(), 0)

    def test_reimport_updates_in_place(self):
        path = self.write_csv(HEADER + "Bodies,Canon 6D,1,EVENT GEAR,,,\n")
        self.run_import(path)

        path = self.write_csv(
            HEADER + "Bodies,Canon 6D,1,NON-EVENT GEAR,retired,SN123,Hour meter broken\n"
        )
        output = self.run_import(path)

        self.assertIn("0 unit(s) created, 1 unit(s) updated", output)
        unit = GearUnit.objects.get()
        self.assertEqual(unit.tag, GearUnit.Tag.NON_EVENT)
        self.assertEqual(unit.status, GearUnit.Status.RETIRED)
        self.assertEqual(unit.serial_number, "SN123")

    def test_bad_row_aborts_everything(self):
        path = self.write_csv(
            HEADER
            + "Bodies,Canon 6D,1,EVENT GEAR,,,\n"
            + "Bodies,Canon 200D,1,SOMETIMES,,,\n"
        )
        with self.assertRaises(CommandError):
            self.run_import(path)
        self.assertEqual(GearUnit.objects.count(), 0)
        self.assertEqual(Category.objects.count(), 0)

    def test_duplicate_unit_number_in_file_aborts(self):
        path = self.write_csv(
            HEADER
            + "Bodies,Canon 6D,1,EVENT GEAR,,,\n"
            + "Bodies,Canon 6D,1,NON-EVENT GEAR,,,\n"
        )
        with self.assertRaises(CommandError):
            self.run_import(path)
        self.assertEqual(GearUnit.objects.count(), 0)

    def test_unknown_column_aborts(self):
        path = self.write_csv(
            "category,model_name,tag,color\nBodies,Canon 6D,EVENT GEAR,red\n"
        )
        with self.assertRaises(CommandError):
            self.run_import(path)
        self.assertEqual(GearUnit.objects.count(), 0)

    def test_missing_file_reports_error(self):
        with self.assertRaises(CommandError):
            self.run_import("does-not-exist.csv")
