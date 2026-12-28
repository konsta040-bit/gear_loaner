from django.contrib.auth import get_user_model
from django.utils import timezone

from gear.models import Category, GearModel, GearUnit
from members.models import MemberProfile

User = get_user_model()


def make_member(username="booker", *, event_gear=False, all_gear=False):
    user = User.objects.create_user(username=username, password="pass")
    profile = MemberProfile.objects.create(
        user=user,
        display_name=username,
        is_member=True,
        terms_accepted_at=timezone.now(),
        can_book_event_gear=event_gear,
        can_book_all_gear=all_gear,
    )
    return user, profile


def make_unit(name="Canon 6D", *, tag=GearUnit.Tag.EVENT, number=1):
    category = Category.objects.create(name=f"Cat-{name}-{number}")
    model = GearModel.objects.create(name=name, category=category)
    return GearUnit.objects.create(model=model, unit_number=number, tag=tag)


def window(hours_a=24, hours_b=48):
    start = timezone.now() + timezone.timedelta(hours=hours_a)
    end = timezone.now() + timezone.timedelta(hours=hours_b)
    return start, end