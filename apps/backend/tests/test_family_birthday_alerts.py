import os
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import func, select
from ved_db import FamilyBirthdayAlert
from ved_db.testing import add_user

from briefing_fakes import FakeFamily, RecordingPush
from ved_backend.briefing.birthday_alerts import FamilyBirthdayAlerts
from ved_backend.briefing.settings_store import BriefingSettingsStore

pytestmark = pytest.mark.skipif(
    not os.environ.get("VED_TEST_DATABASE_URL"),
    reason="Set VED_TEST_DATABASE_URL to run database-backed tests",
)

ZONE = ZoneInfo("Asia/Kolkata")
HARSH_EMAIL = "harsh@example.com"
AMMA_EMAIL = "amma@example.com"
RAVI_EMAIL = "ravi@example.com"


def local(day: int, hour: int, minute: int = 0, year: int = 2026) -> datetime:
    return datetime(year, 12, day, hour, minute, tzinfo=ZONE)


def entry(person_id, name, email, birthday, language="en") -> dict:
    return {
        "id": person_id,
        "name": name,
        "aliases": [],
        "relation": None,
        "email": email,
        "birthday": birthday,
        "language": language,
    }


FAMILY = [
    entry("p1", "Harsh", HARSH_EMAIL, "2001-12-06", "en"),
    entry("p2", "Amma", AMMA_EMAIL, "--03-03", "te"),
    entry("p3", "Ravi", RAVI_EMAIL, "--07-20", "hi"),
    entry("p4", "Cousin", None, "--05-05", "en"),
]


class World:
    def __init__(self, session_factory, users, family=FAMILY, devices=None):
        self.session_factory = session_factory
        self.users = users
        self.push = RecordingPush(
            devices=[u.id for u in users.values()] if devices is None else devices
        )
        self.store = BriefingSettingsStore(session_factory)
        self.alerts = FamilyBirthdayAlerts(
            session_factory,
            self.push,
            FakeFamily(family),
            self.store,
            timezone="Asia/Kolkata",
        )

    def bodies(self, who: str) -> list[str]:
        return self.push.bodies_for(self.users[who].id)

    async def claims(self) -> int:
        async with self.session_factory() as session:
            return await session.scalar(
                select(func.count()).select_from(FamilyBirthdayAlert)
            )


@pytest.fixture
async def world(session_factory):
    async with session_factory() as session:
        users = {
            "harsh": await add_user(session, HARSH_EMAIL),
            "amma": await add_user(session, AMMA_EMAIL),
            "ravi": await add_user(session, RAVI_EMAIL),
        }
    return World(session_factory, users)


async def test_everyone_else_is_told_and_the_birthday_person_is_greeted(world):
    sent = await world.alerts.run(local(6, 9, 0))

    assert sent == 3
    assert world.bodies("harsh") == [
        "🎂 Happy birthday, Harsh! Wishing you a wonderful day."
    ]
    assert world.bodies("amma") == ["🎂 ఈరోజు Harsh పుట్టినరోజు"]
    assert world.bodies("ravi") == ["🎂 आज Harsh का जन्मदिन है"]


async def test_the_birthday_person_does_not_get_the_alert_about_themselves(world):
    await world.alerts.run(local(6, 9, 0))

    assert all("Today is" not in body for body in world.bodies("harsh"))
    assert len(world.bodies("harsh")) == 1


async def test_it_waits_until_nine(world):
    assert await world.alerts.run(local(6, 8, 59)) == 0
    assert world.push.sent == []
    assert await world.alerts.run(local(6, 9, 0)) == 3


async def test_nothing_is_sent_on_other_days(world):
    assert await world.alerts.run(local(5, 12, 0)) == 0
    assert await world.alerts.run(local(7, 12, 0)) == 0


async def test_each_person_is_told_once_even_across_restarts(world, session_factory):
    await world.alerts.run(local(6, 9, 0))
    await world.alerts.run(local(6, 9, 1))
    restarted = World(session_factory, world.users)
    await restarted.alerts.run(local(6, 15, 0))

    assert len(world.push.sent) == 3
    assert restarted.push.sent == []
    assert await world.claims() == 3


async def test_the_same_birthday_next_year_is_announced_again(world):
    await world.alerts.run(local(6, 9, 0))
    await world.alerts.run(local(6, 9, 0, year=2027))

    assert len(world.bodies("amma")) == 2


async def test_people_without_a_ved_account_are_skipped(session_factory):
    async with session_factory() as session:
        amma = await add_user(session, AMMA_EMAIL)
    world = World(session_factory, {"amma": amma})

    sent = await world.alerts.run(local(6, 9, 0))

    assert sent == 1
    assert world.bodies("amma") == ["🎂 ఈరోజు Harsh పుట్టినరోజు"]


async def test_a_celebrant_without_an_account_still_notifies_the_family(
    session_factory,
):
    async with session_factory() as session:
        amma = await add_user(session, AMMA_EMAIL)
    world = World(session_factory, {"amma": amma})

    await world.alerts.run(local(6, 9, 0))

    assert [who for who, _ in world.push.sent] == [amma.id]


async def test_people_without_push_devices_are_skipped_and_can_catch_up(world):
    world.push.devices.discard(world.users["amma"].id)

    first = await world.alerts.run(local(6, 9, 0))
    world.push.devices.add(world.users["amma"].id)
    second = await world.alerts.run(local(6, 11, 0))

    assert first == 2
    assert second == 1
    assert world.bodies("amma") == ["🎂 ఈరోజు Harsh పుట్టినరోజు"]


async def test_the_opt_out_skips_alerts_about_others(world):
    await world.store.update(world.users["amma"].id, birthday_alerts=False)

    await world.alerts.run(local(6, 9, 0))

    assert world.bodies("amma") == []
    assert len(world.bodies("ravi")) == 1


async def test_the_birthday_person_is_still_greeted_after_opting_out(world):
    await world.store.update(world.users["harsh"].id, birthday_alerts=False)

    await world.alerts.run(local(6, 9, 0))

    assert len(world.bodies("harsh")) == 1


async def test_opting_in_is_the_default_without_a_settings_row(world):
    assert (await world.store.get(world.users["ravi"].id)).birthday_alerts is True
    await world.alerts.run(local(6, 9, 0))

    assert len(world.bodies("ravi")) == 1


async def test_two_birthdays_on_one_day_each_get_a_message(session_factory):
    family = [
        entry("p1", "Harsh", HARSH_EMAIL, "--12-06", "en"),
        entry("p2", "Amma", AMMA_EMAIL, "--12-06", "en"),
        entry("p3", "Ravi", RAVI_EMAIL, "--07-20", "en"),
    ]
    async with session_factory() as session:
        users = {
            "harsh": await add_user(session, HARSH_EMAIL),
            "amma": await add_user(session, AMMA_EMAIL),
            "ravi": await add_user(session, RAVI_EMAIL),
        }
    world = World(session_factory, users, family=family)

    await world.alerts.run(local(6, 9, 0))

    assert sorted(world.bodies("ravi")) == [
        "🎂 Today is Amma's birthday",
        "🎂 Today is Harsh's birthday",
    ]
    assert sorted(world.bodies("harsh")) == [
        "🎂 Happy birthday, Harsh! Wishing you a wonderful day.",
        "🎂 Today is Amma's birthday",
    ]


async def test_a_leap_day_birthday_is_announced_on_the_28th_in_other_years(
    session_factory,
):
    family = [
        entry("p1", "Leap", HARSH_EMAIL, "--02-29", "en"),
        entry("p2", "Amma", AMMA_EMAIL, "--03-03", "en"),
    ]
    async with session_factory() as session:
        users = {
            "harsh": await add_user(session, HARSH_EMAIL),
            "amma": await add_user(session, AMMA_EMAIL),
        }
    world = World(session_factory, users, family=family)
    moment = datetime(2027, 2, 28, 9, 0, tzinfo=ZONE)

    assert await world.alerts.run(moment) == 2
    assert world.bodies("amma") == ["🎂 Today is Leap's birthday"]


async def test_birthdays_are_judged_in_the_configured_zone(world):
    still_the_fifth_in_kolkata = datetime(2026, 12, 5, 23, 0, tzinfo=UTC)
    nine_in_kolkata = datetime(2026, 12, 6, 3, 30, tzinfo=UTC)

    assert await world.alerts.run(still_the_fifth_in_kolkata) == 0
    assert await world.alerts.run(nine_in_kolkata) == 3


async def test_nothing_is_sent_when_push_is_not_configured(world):
    world.push.configured = False

    assert await world.alerts.run(local(6, 9, 0)) == 0
    assert await world.claims() == 0


async def test_a_push_nobody_received_is_retried(world):
    world.push._sent_count = 0

    assert await world.alerts.run(local(6, 9, 0)) == 0
    assert await world.claims() == 0
    world.push._sent_count = 1
    assert await world.alerts.run(local(6, 9, 1)) == 3


async def test_a_push_that_raises_is_retried_later(world):
    original = world.push.send

    async def failing(user_id, notification):
        raise RuntimeError("push service down")

    world.push.send = failing
    assert await world.alerts.run(local(6, 9, 0)) == 0
    world.push.send = original

    assert await world.alerts.run(local(6, 9, 1)) == 3


async def test_an_empty_directory_does_nothing(session_factory):
    world = World(session_factory, {}, family=[])

    assert await world.alerts.run(local(6, 9, 0)) == 0
