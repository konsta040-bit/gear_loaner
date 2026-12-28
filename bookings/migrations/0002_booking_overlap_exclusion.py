"""PostgreSQL-only EXCLUDE constraint for per-unit booking overlaps.

SQLite (local laptop dev) relies on the same rules in ``bookings.services``;
CI and production use PostgreSQL where the database also enforces them.
"""

from django.contrib.postgres.constraints import ExclusionConstraint
from django.contrib.postgres.fields import RangeOperators
from django.db import migrations, models
from django.db.models import F, Func, Q


def tstzrange_expr():
    return Func(
        F("pickup_at"),
        F("return_at"),
        function="tstzrange",
        template="tstzrange(%(expressions)s, '[)')",
    )


OVERLAP_CONSTRAINT = ExclusionConstraint(
    name="exclude_overlapping_active_unit_bookings",
    expressions=[
        (F("gear_unit"), RangeOperators.EQUAL),
        (tstzrange_expr(), RangeOperators.OVERLAPS),
    ],
    condition=Q(counts_for_overlap=True),
    violation_error_message=(
        "This gear unit already has an overlapping booking for these times."
    ),
)


def apply_postgres_overlap(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    schema_editor.execute("CREATE EXTENSION IF NOT EXISTS btree_gist")
    model = apps.get_model("bookings", "BookingLine")
    schema_editor.add_constraint(model, OVERLAP_CONSTRAINT)


def remove_postgres_overlap(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    model = apps.get_model("bookings", "BookingLine")
    schema_editor.remove_constraint(model, OVERLAP_CONSTRAINT)


class Migration(migrations.Migration):

    dependencies = [
        ("bookings", "0001_initial"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RunPython(
                    apply_postgres_overlap,
                    remove_postgres_overlap,
                ),
            ],
            state_operations=[
                migrations.AddConstraint(
                    model_name="bookingline",
                    constraint=OVERLAP_CONSTRAINT,
                ),
            ],
        ),
    ]