from django.db.models.signals import post_save, pre_save
from django.dispatch import receiver

from gear.models import GearUnit

from .services import refresh_lines_after_unit_change


@receiver(pre_save, sender=GearUnit)
def remember_gear_unit_tag(sender, instance, **kwargs):
    if instance.pk:
        try:
            old = GearUnit.objects.get(pk=instance.pk)
            instance._previous_tag = old.tag
            instance._previous_status = old.status
        except GearUnit.DoesNotExist:
            instance._previous_tag = None
            instance._previous_status = None
    else:
        instance._previous_tag = None
        instance._previous_status = None


@receiver(post_save, sender=GearUnit)
def update_group_bookings_for_unit(sender, instance, created, **kwargs):
    old_tag = getattr(instance, "_previous_tag", None)
    old_status = getattr(instance, "_previous_status", None)
    tag_changed = created or (old_tag is not None and old_tag != instance.tag)
    status_changed = created or (
        old_status is not None and old_status != instance.status
    )
    if not (created or tag_changed or status_changed):
        return
    refresh_lines_after_unit_change(
        instance,
        old_tag=old_tag if tag_changed and not created else None,
    )