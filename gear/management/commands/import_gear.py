"""Import a reviewed gear CSV into categories, models and units.

Usage:
    python manage.py import_gear data/gear_seed.csv
    python manage.py import_gear data/gear_seed.csv --dry-run

CSV columns (header required, in this order or any order):
    category, model_name, unit_number, tag, status,
    serial_number, condition_notes, location, label

Required: category, model_name, tag. Everything else may be blank.
One row is one physical unit — that is the point of the file: it is the
checklist for putting number labels on the real gear.

Rules:
* tag accepts "EVENT GEAR"/"event" or "NON-EVENT GEAR"/"non-event"
  (case-insensitive, underscores and extra spaces tolerated).
* status accepts loanable (default when blank), not loanable,
  out of service, retired.
* unit_number may be blank; the next number above the highest number
  already used for that model (in the database or the file) is assigned.
  Numbers are never reused, so a label always refers to one physical unit.
* Re-running the import updates existing rows in place (matched by
  category + model name + unit number), so a corrected CSV can be
  re-imported safely. The import is all-or-nothing: any bad row aborts
  the whole import with every problem listed.
"""

import csv

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from gear.models import Category, GearModel, GearUnit

REQUIRED_COLUMNS = {"category", "model_name", "tag"}
OPTIONAL_COLUMNS = {
    "unit_number",
    "status",
    "serial_number",
    "condition_notes",
    "location",
    "label",
}
KNOWN_COLUMNS = REQUIRED_COLUMNS | OPTIONAL_COLUMNS

TAG_ALIASES = {
    "event": GearUnit.Tag.EVENT,
    "event gear": GearUnit.Tag.EVENT,
    "eventgear": GearUnit.Tag.EVENT,
    "non-event": GearUnit.Tag.NON_EVENT,
    "non-event gear": GearUnit.Tag.NON_EVENT,
    "non event": GearUnit.Tag.NON_EVENT,
    "non event gear": GearUnit.Tag.NON_EVENT,
    "nonevent": GearUnit.Tag.NON_EVENT,
    "not event": GearUnit.Tag.NON_EVENT,
}

STATUS_ALIASES = {
    "": GearUnit.Status.LOANABLE,
    "loanable": GearUnit.Status.LOANABLE,
    "available": GearUnit.Status.LOANABLE,
    "not loanable": GearUnit.Status.NOT_LOANABLE,
    "not_loanable": GearUnit.Status.NOT_LOANABLE,
    "internal use": GearUnit.Status.NOT_LOANABLE,
    "out of service": GearUnit.Status.OUT_OF_SERVICE,
    "out_of_service": GearUnit.Status.OUT_OF_SERVICE,
    "broken": GearUnit.Status.OUT_OF_SERVICE,
    "retired": GearUnit.Status.RETIRED,
}


def _normalise(value):
    return " ".join((value or "").strip().lower().replace("_", " ").split())


class Command(BaseCommand):
    help = "Import a reviewed gear CSV (one row per physical unit)."

    def add_arguments(self, parser):
        parser.add_argument("csv_path", help="Path to the CSV file to import.")
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Validate and report what would change, without saving.",
        )

    def handle(self, *args, **options):
        rows = self._read_rows(options["csv_path"])
        try:
            with transaction.atomic():
                summary = self._apply(rows)
                if options["dry_run"]:
                    transaction.set_rollback(True)
        except CommandError:
            raise

        verb = "Would import" if options["dry_run"] else "Imported"
        self.stdout.write(
            self.style.SUCCESS(
                f"{verb}: {summary['units_created']} unit(s) created, "
                f"{summary['units_updated']} unit(s) updated, "
                f"across {summary['models']} model(s) in "
                f"{summary['categories']} category(ies)."
            )
        )
        if options["dry_run"]:
            self.stdout.write("Dry run: nothing was saved.")

    # -- reading / validation ----------------------------------------

    def _read_rows(self, path):
        try:
            handle = open(path, newline="", encoding="utf-8-sig")
        except OSError as exc:
            raise CommandError(f"Cannot open {path}: {exc}") from exc

        with handle:
            reader = csv.DictReader(handle)
            if reader.fieldnames is None:
                raise CommandError("CSV file is empty (no header row).")
            header = [name.strip() for name in reader.fieldnames if name]
            unknown = set(header) - KNOWN_COLUMNS
            if unknown:
                raise CommandError(
                    "Unknown column(s): "
                    + ", ".join(sorted(unknown))
                    + ". Known columns: "
                    + ", ".join(sorted(KNOWN_COLUMNS))
                    + "."
                )
            missing = REQUIRED_COLUMNS - set(header)
            if missing:
                raise CommandError(
                    "Missing required column(s): " + ", ".join(sorted(missing)) + "."
                )

            errors = []
            rows = []
            for line_no, raw in enumerate(reader, start=2):
                if raw is None or all(
                    (v or "").strip() == "" for v in raw.values() if v is not None
                ):
                    continue  # blank line
                row = self._validate_row(raw, line_no, errors)
                if row is not None:
                    rows.append(row)

        if errors:
            raise CommandError(
                "CSV has problems; nothing was imported:\n"
                + "\n".join(f"  line {n}: {msg}" for n, msg in errors)
            )
        if not rows:
            raise CommandError("CSV contains no data rows.")
        return rows

    def _validate_row(self, raw, line_no, errors):
        def get(column):
            return (raw.get(column) or "").strip()

        category = get("category")
        model_name = get("model_name")
        if not category:
            errors.append((line_no, "category is empty"))
        if not model_name:
            errors.append((line_no, "model_name is empty"))

        tag_key = _normalise(get("tag"))
        tag = TAG_ALIASES.get(tag_key)
        if tag is None:
            errors.append(
                (
                    line_no,
                    f"tag {get('tag')!r} is not EVENT GEAR or NON-EVENT GEAR",
                )
            )

        status_key = _normalise(get("status"))
        status = STATUS_ALIASES.get(status_key)
        if status is None:
            errors.append((line_no, f"status {get('status')!r} is not recognised"))

        unit_number = None
        raw_number = get("unit_number")
        if raw_number:
            try:
                unit_number = int(raw_number)
            except ValueError:
                errors.append((line_no, f"unit_number {raw_number!r} is not a number"))
            else:
                if unit_number < 1:
                    errors.append((line_no, "unit_number must be at least 1"))
                    unit_number = None

        if errors and errors[-1][0] == line_no:
            return None

        return {
            "line_no": line_no,
            "category": category,
            "model_name": model_name,
            "unit_number": unit_number,  # None = assign on apply
            "tag": tag,
            "status": status,
            "serial_number": get("serial_number"),
            "condition_notes": get("condition_notes"),
            "location": get("location"),
            "label": get("label"),
        }

    # -- applying ------------------------------------------------------

    def _apply(self, rows):
        # First pass: check duplicates within the file and work out the
        # next free unit number per model, so auto-assigned numbers can
        # never collide with an explicit number further down the file.
        seen = {}
        explicit_max = {}
        for row in rows:
            key = (row["category"].lower(), row["model_name"].lower(), row["unit_number"])
            if row["unit_number"] is not None:
                if key in seen:
                    raise CommandError(
                        f"Duplicate unit in CSV: lines {seen[key]} and "
                        f"{row['line_no']} both set unit_number "
                        f"{row['unit_number']} for "
                        f"{row['model_name']!r} ({row['category']!r})."
                    )
                seen[key] = row["line_no"]
                model_key = key[:2]
                explicit_max[model_key] = max(
                    explicit_max.get(model_key, 0), row["unit_number"]
                )

        next_number = {}

        def assign_number(category_name, model_name):
            model_key = (category_name.lower(), model_name.lower())
            if model_key not in next_number:
                existing_max = (
                    GearUnit.objects.filter(
                        model__name__iexact=model_name,
                        model__category__name__iexact=category_name,
                    )
                    .order_by("-unit_number")
                    .values_list("unit_number", flat=True)
                    .first()
                ) or 0
                next_number[model_key] = max(existing_max, explicit_max.get(model_key, 0))
            next_number[model_key] += 1
            return next_number[model_key]

        categories = {}
        models = {}
        units_created = 0
        units_updated = 0

        for row in rows:
            category_key = row["category"].lower()
            if category_key not in categories:
                category, _ = Category.objects.get_or_create(
                    name__iexact=row["category"],
                    defaults={"name": row["category"]},
                )
                categories[category_key] = category
            category = categories[category_key]

            model_key = (category_key, row["model_name"].lower())
            if model_key not in models:
                gear_model, _ = GearModel.objects.get_or_create(
                    category=category,
                    name__iexact=row["model_name"],
                    defaults={"name": row["model_name"]},
                )
                models[model_key] = gear_model
            gear_model = models[model_key]

            unit_number = row["unit_number"]
            if unit_number is None:
                unit_number = assign_number(row["category"], row["model_name"])

            unit, created = GearUnit.objects.update_or_create(
                model=gear_model,
                unit_number=unit_number,
                defaults={
                    "tag": row["tag"],
                    "status": row["status"],
                    "label": row["label"],
                    "serial_number": row["serial_number"],
                    "condition_notes": row["condition_notes"],
                    "location": row["location"],
                },
            )
            if created:
                units_created += 1
            else:
                units_updated += 1

        return {
            "categories": len(categories),
            "models": len(models),
            "units_created": units_created,
            "units_updated": units_updated,
        }
