import os
import uuid
from datetime import UTC, date, datetime, time
from zoneinfo import ZoneInfo

import httpx2
import pytest
from sqlalchemy import select
from ved_db import (
    BriefingSettings,
    Conversation,
    Person,
    Reminder,
)
from ved_db.testing import add_user

from briefing_fakes import FakeFamily, FakeProvider, FakeRemote, RecordingPush
from ved_backend.briefing.birthday_alerts import FamilyBirthdayAlerts
from ved_backend.briefing.content import BriefingContext
from ved_backend.briefing.scheduler import BriefingScheduler
from ved_backend.briefing.service import BriefingService, UnknownUserError
from ved_backend.briefing.settings_store import BriefingSettingsStore
from ved_backend.briefing.sources import BirthdaysSource, OwnRemindersSource
from ved_backend.briefing.wiring import Briefing, default_sources
from ved_backend.briefing.writer import BriefingWriter
from ved_backend.family import Family
from ved_backend.main import app
from ved_backend.tools.toolbox import PLAN
from ved_backend.users import current_user

pytestmark = pytest.mark.skipif(
    not os.environ.get("VED_TEST_DATABASE_URL"),
    reason="Set VED_TEST_DATABASE_URL to run database-backed tests",
)

ZONE = ZoneInfo("Asia/Kolkata")
OWNER_EMAIL = "owner@example.com"
SEVEN_THIRTY = time(7, 30)


def local(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 12, day, hour, minute, tzinfo=ZONE)


def person_entry(**fields) -> dict:
    return {"id": "p1", "name": "Harsh", "aliases": [], **fields}


class Stack:
    def __init__(self, session_factory, *, family=None, remote=None, push=None):
        self.store = BriefingSettingsStore(session_factory)
        self.push = push or RecordingPush()
        self.provider = FakeProvider()
        self.remote = remote or FakeRemote()
        self.family = family or FakeFamily()
        self.session_factory = session_factory
        self.service = BriefingService(
            session_factory,
            self.push,
            self.family,
            BriefingWriter(self.provider),
            default_sources(session_factory, self.remote),
            timezone="Asia/Kolkata",
            owner_email=OWNER_EMAIL,
        )
        alerts = FamilyBirthdayAlerts(
            session_factory, self.push, self.family, self.store, timezone="Asia/Kolkata"
        )
        self.scheduler = BriefingScheduler(
            self.store, self.service, alerts, timezone="Asia/Kolkata", poll_seconds=30
        )


async def conversations_of(session_factory, user) -> list[Conversation]:
    async with session_factory() as session:
        rows = await session.scalars(
            select(Conversation).where(Conversation.user_id == user.id)
        )
        found = list(rows)
        for conversation in found:
            await session.refresh(conversation, ["messages"])
        return found


async def test_defaults_are_off_at_seven_thirty_with_birthday_alerts_on(
    session_factory, user
):
    preferences = await BriefingSettingsStore(session_factory).get(user.id)

    assert preferences.enabled is False
    assert preferences.send_at == SEVEN_THIRTY
    assert preferences.birthday_alerts is True


async def test_updates_change_only_what_is_given(session_factory, user):
    store = BriefingSettingsStore(session_factory)

    await store.update(user.id, enabled=True)
    await store.update(user.id, send_at=time(6, 45))
    preferences = await store.update(user.id, birthday_alerts=False)

    assert preferences.enabled is True
    assert preferences.send_at == time(6, 45)
    assert preferences.birthday_alerts is False


async def test_an_empty_update_changes_nothing(session_factory, user):
    store = BriefingSettingsStore(session_factory)
    await store.update(user.id, enabled=True)

    assert (await store.update(user.id)).enabled is True


async def test_settings_belong_to_one_person(session_factory, user, other_user):
    store = BriefingSettingsStore(session_factory)
    await store.update(user.id, enabled=True)

    assert (await store.get(other_user.id)).enabled is False


async def test_a_briefing_is_saved_as_a_conversation_and_pushed(session_factory, user):
    stack = Stack(
        session_factory,
        family=FakeFamily([person_entry(email=user.email, language="te", name="హర్ష")]),
        push=RecordingPush(devices=[]),
    )
    async with session_factory() as session:
        session.add(Reminder(user_id=user.id, text="Call Amma", due_at=local(6, 18)))
        await session.commit()

    result = await stack.service.deliver(user.id, local(6, 7, 30))

    assert result.devices_reached == 1
    ((recipient, notification),) = stack.push.sent
    assert recipient == user.id
    assert notification.title == "శుభోదయం, హర్ష"
    assert notification.body == "Good morning! Here is your day."
    assert notification.tag == "briefing"
    assert notification.url == f"/?c={result.conversation_id}"
    (conversation,) = await conversations_of(session_factory, user)
    assert conversation.id == result.conversation_id
    assert conversation.title == "Briefing — 6 Dec 2026"
    (message,) = conversation.messages
    assert message.role == "assistant"
    assert message.text == "Good morning! Here is your day."
    facts = stack.provider.requests[0]["messages"][0].text
    assert "Write in: Telugu, in Telugu script" in facts
    assert "Call Amma" in facts


async def test_the_title_uses_the_account_name_without_a_directory_match(
    session_factory,
):
    async with session_factory() as session:
        named = await add_user(session, "named@example.com")
        named.name = "Priya"
        await session.commit()
    stack = Stack(session_factory)

    await stack.service.deliver(named.id, local(6, 7, 30))

    assert stack.push.sent[0][1].title == "Good morning, Priya"


async def test_without_push_configured_the_briefing_is_still_saved(
    session_factory, user
):
    stack = Stack(session_factory, push=RecordingPush(configured=False))

    result = await stack.service.deliver(user.id, local(6, 7, 30))

    assert result.devices_reached == 0
    assert stack.push.sent == []
    assert len(await conversations_of(session_factory, user)) == 1


async def test_a_push_that_raises_does_not_lose_the_briefing(session_factory, user):
    class ExplodingPush(RecordingPush):
        async def send(self, user_id, notification):
            raise RuntimeError("push service down")

    stack = Stack(session_factory, push=ExplodingPush())

    result = await stack.service.deliver(user.id, local(6, 7, 30))

    assert result.devices_reached == 0
    assert len(await conversations_of(session_factory, user)) == 1


async def test_an_unknown_user_is_an_error(session_factory):
    stack = Stack(session_factory)

    with pytest.raises(UnknownUserError):
        await stack.service.deliver(uuid.uuid4(), local(6, 7, 30))


async def test_every_source_failing_still_sends_a_greeting(session_factory, user):
    stack = Stack(session_factory)
    stack.remote.replies = {
        (PLAN, "list_my_tasks"): RuntimeError("down"),
        (PLAN, "my_due_reminders"): RuntimeError("down"),
    }

    result = await stack.service.deliver(user.id, local(6, 7, 30))

    assert stack.provider.requests == []
    assert result.devices_reached == 1
    assert "Nothing on your list" in stack.push.sent[0][1].body


async def test_one_failing_source_does_not_hide_the_others(session_factory, user):
    async with session_factory() as session:
        session.add(Reminder(user_id=user.id, text="Water plants", due_at=local(6, 9)))
        await session.commit()
    stack = Stack(session_factory)
    stack.remote.replies = {
        (PLAN, "list_my_tasks"): RuntimeError("down"),
        (PLAN, "my_due_reminders"): [
            {
                "headline": "Take tablet",
                "kind": "tablet",
                "overdue": False,
                "occurrence": {"day": "2026-12-06", "time": "08:00"},
            }
        ],
    }

    await stack.service.deliver(user.id, local(6, 7, 30))

    facts = stack.provider.requests[0]["messages"][0].text
    assert "Take tablet at 08:00" in facts
    assert "Water plants" in facts
    assert "Tasks due today" not in facts


async def test_the_owner_gets_home_server_health_and_others_do_not(
    session_factory, user
):
    async with session_factory() as session:
        owner = await add_user(session, OWNER_EMAIL)
    machines = {"machines": [{"name": "noddy", "disks": [], "error": None}]}
    replies = {
        ("home", "machines_status"): machines,
        ("home", "recent_deploys"): {"deploys": []},
    }
    owner_stack = Stack(session_factory, remote=FakeRemote(replies))
    other_stack = Stack(session_factory, remote=FakeRemote(replies))
    for stack in (owner_stack, other_stack):
        stack.remote.replies[(PLAN, "list_my_tasks")] = []
        stack.remote.replies[(PLAN, "my_due_reminders")] = []

    await owner_stack.service.deliver(owner.id, local(6, 7, 30))
    await other_stack.service.deliver(user.id, local(6, 7, 30))

    assert "Home server" in owner_stack.provider.requests[0]["messages"][0].text
    assert other_stack.provider.requests == []
    assert ("home", "machines_status") not in other_stack.remote.calls


def birthday_context(user, family, person=None) -> BriefingContext:
    return BriefingContext(
        user=user,
        now=local(6, 7, 30),
        today=date(2026, 12, 6),
        zone=ZONE,
        family=family,
        person=person,
        is_owner=False,
    )


async def test_birthdays_cover_today_and_the_next_seven_days(session_factory, user):
    family = Family.model_validate(
        {
            "people": [
                person_entry(id="a", name="Amma", birthday="--12-06"),
                person_entry(id="b", name="Ravi", birthday="--12-07"),
                person_entry(id="c", name="Teja", birthday="--12-13"),
                person_entry(id="d", name="Far", birthday="--12-14"),
                person_entry(id="e", name="Past", birthday="--12-05"),
                person_entry(id="f", name="Unknown", birthday=None),
            ]
        }
    )

    section = await BirthdaysSource(session_factory).gather(
        birthday_context(user, family)
    )

    assert section.lines == (
        "Amma's birthday is today",
        "Ravi's birthday is tomorrow",
        "Teja's birthday is in 7 days (Sun 13 Dec)",
    )


async def test_your_own_birthday_is_worded_as_yours(session_factory, user):
    family = Family.model_validate(
        {"people": [person_entry(id="me", name="Harsh", birthday="--12-06")]}
    )

    section = await BirthdaysSource(session_factory).gather(
        birthday_context(user, family, family.people[0])
    )

    assert section.lines == ("Your birthday is today",)


async def test_the_persons_own_people_list_is_included_without_duplicates(
    session_factory, user, other_user
):
    async with session_factory() as session:
        session.add_all(
            [
                Person(
                    user_id=user.id,
                    name="Neighbour",
                    birth_month=12,
                    birth_day=9,
                    birth_year=1990,
                ),
                Person(user_id=user.id, name="amma", birth_month=12, birth_day=6),
                Person(user_id=user.id, name="Later", birth_month=6, birth_day=1),
                Person(user_id=other_user.id, name="Hers", birth_month=12, birth_day=7),
            ]
        )
        await session.commit()
    family = Family.model_validate(
        {"people": [person_entry(id="a", name="Amma", birthday="--12-06")]}
    )

    section = await BirthdaysSource(session_factory).gather(
        birthday_context(user, family)
    )

    assert section.lines == (
        "Amma's birthday is today",
        "Neighbour's birthday is in 3 days (Wed 9 Dec), turning 36",
    )


async def test_a_leap_day_birthday_counts_on_the_28th_in_other_years(
    session_factory, user
):
    family = Family.model_validate(
        {"people": [person_entry(id="l", name="Leap", birthday="--02-29")]}
    )
    context = BriefingContext(
        user=user,
        now=datetime(2027, 2, 27, 7, 30, tzinfo=ZONE),
        today=date(2027, 2, 27),
        zone=ZONE,
        family=family,
        person=None,
        is_owner=False,
    )

    section = await BirthdaysSource(session_factory).gather(context)

    assert section.lines == ("Leap's birthday is tomorrow",)


async def test_own_reminders_cover_only_todays_open_non_birthday_ones(
    session_factory, user, other_user
):
    async with session_factory() as session:
        person = Person(user_id=user.id, name="Ravi", birth_month=12, birth_day=6)
        session.add(person)
        await session.flush()
        session.add_all(
            [
                Reminder(user_id=user.id, text="Morning walk", due_at=local(6, 6)),
                Reminder(user_id=user.id, text="Late night", due_at=local(6, 23, 59)),
                Reminder(user_id=user.id, text="Yesterday", due_at=local(5, 23, 59)),
                Reminder(user_id=user.id, text="Tomorrow", due_at=local(7, 0)),
                Reminder(
                    user_id=user.id,
                    text="Done",
                    due_at=local(6, 8),
                    completed_at=local(6, 7),
                ),
                Reminder(
                    user_id=user.id,
                    text="Ravi turns 30 today",
                    due_at=local(6, 9),
                    person_id=person.id,
                ),
                Reminder(user_id=other_user.id, text="Not mine", due_at=local(6, 9)),
            ]
        )
        await session.commit()

    section = await OwnRemindersSource(session_factory).gather(
        birthday_context(user, Family())
    )

    assert section.lines == ("Morning walk — 6:00 AM", "Late night — 11:59 PM")


async def enabled_stack(session_factory, user, **options) -> Stack:
    stack = Stack(session_factory, **options)
    await stack.store.update(user.id, enabled=True, send_at=SEVEN_THIRTY)
    return stack


async def test_the_scheduler_sends_at_the_chosen_time(session_factory, user):
    stack = await enabled_stack(session_factory, user)

    assert await stack.scheduler.tick(local(6, 7, 29)) == 0
    assert await stack.scheduler.tick(local(6, 7, 30)) == 1
    assert len(stack.push.sent) == 1


async def test_a_briefing_goes_out_once_a_day(session_factory, user):
    stack = await enabled_stack(session_factory, user)

    await stack.scheduler.tick(local(6, 7, 30))
    await stack.scheduler.tick(local(6, 7, 31))
    await stack.scheduler.tick(local(6, 9, 0))

    assert len(stack.push.sent) == 1
    assert len(await conversations_of(session_factory, user)) == 1


async def test_a_restart_does_not_repeat_the_briefing(session_factory, user):
    first = await enabled_stack(session_factory, user)
    await first.scheduler.tick(local(6, 7, 30))

    after_restart = Stack(session_factory, push=first.push)
    await after_restart.scheduler.tick(local(6, 7, 45))

    assert len(first.push.sent) == 1


async def test_the_next_day_sends_again(session_factory, user):
    stack = await enabled_stack(session_factory, user)

    await stack.scheduler.tick(local(6, 7, 30))
    await stack.scheduler.tick(local(7, 7, 30))

    assert len(stack.push.sent) == 2


async def test_a_briefing_missed_by_downtime_is_sent_within_two_hours(
    session_factory, user
):
    stack = await enabled_stack(session_factory, user)

    assert await stack.scheduler.tick(local(6, 9, 15)) == 1


async def test_a_briefing_missed_by_more_than_two_hours_is_skipped(
    session_factory, user
):
    stack = await enabled_stack(session_factory, user)

    assert await stack.scheduler.tick(local(6, 9, 45)) == 0
    assert stack.push.sent == []
    assert await stack.scheduler.tick(local(7, 7, 30)) == 1


async def test_nobody_is_briefed_until_they_turn_it_on(session_factory, user):
    stack = Stack(session_factory)
    await stack.store.update(user.id, send_at=SEVEN_THIRTY)

    assert await stack.scheduler.tick(local(6, 7, 30)) == 0


async def test_each_person_gets_their_own_time(session_factory, user, other_user):
    stack = Stack(session_factory)
    await stack.store.update(user.id, enabled=True, send_at=time(7, 0))
    await stack.store.update(other_user.id, enabled=True, send_at=time(8, 0))

    await stack.scheduler.tick(local(6, 7, 15))
    assert [who for who, _ in stack.push.sent] == [user.id]

    await stack.scheduler.tick(local(6, 8, 15))
    assert [who for who, _ in stack.push.sent] == [user.id, other_user.id]


async def test_the_same_instant_follows_the_configured_timezone(session_factory, user):
    stack = await enabled_stack(session_factory, user)
    seven_thirty_in_new_york = datetime(2026, 12, 6, 12, 30, tzinfo=UTC)

    assert await stack.scheduler.tick(seven_thirty_in_new_york) == 0
    assert await stack.scheduler.tick(datetime(2026, 12, 6, 2, 0, tzinfo=UTC)) == 1


async def test_a_failed_briefing_is_retried_while_still_due(session_factory, user):
    stack = await enabled_stack(session_factory, user)
    original = stack.service.deliver
    attempts = []

    async def flaky(user_id, now=None):
        attempts.append(now)
        if len(attempts) == 1:
            raise RuntimeError("database hiccup")
        return await original(user_id, now)

    stack.service.deliver = flaky

    assert await stack.scheduler.tick(local(6, 7, 30)) == 0
    assert await stack.scheduler.tick(local(6, 7, 31)) == 1
    assert await stack.scheduler.tick(local(6, 7, 32)) == 0
    assert len(attempts) == 2


async def test_one_persons_failure_does_not_block_another(
    session_factory, user, other_user
):
    stack = Stack(session_factory)
    await stack.store.update(user.id, enabled=True, send_at=SEVEN_THIRTY)
    await stack.store.update(other_user.id, enabled=True, send_at=SEVEN_THIRTY)
    original = stack.service.deliver

    async def broken_for_first(user_id, now=None):
        if user_id == user.id:
            raise RuntimeError("boom")
        return await original(user_id, now)

    stack.service.deliver = broken_for_first

    assert await stack.scheduler.tick(local(6, 7, 30)) == 1
    assert [who for who, _ in stack.push.sent] == [other_user.id]


async def test_two_schedulers_cannot_both_claim_a_day(session_factory, user):
    store = BriefingSettingsStore(session_factory)
    await store.update(user.id, enabled=True)
    day = date(2026, 12, 6)

    assert await store.claim(user.id, day) is True
    assert await store.claim(user.id, day) is False
    await store.release(user.id, day)
    assert await store.claim(user.id, day) is True


async def test_the_last_briefing_day_is_stored(session_factory, user):
    stack = await enabled_stack(session_factory, user)

    await stack.scheduler.tick(local(6, 7, 30))

    async with session_factory() as session:
        row = await session.get(BriefingSettings, user.id)
    assert row.last_briefing_on == date(2026, 12, 6)


@pytest.fixture
def api(session_factory, user, other_user):
    stack = Stack(session_factory, push=RecordingPush(devices=[user.id]))
    previous = getattr(app.state, "briefing", None)
    app.state.briefing = Briefing(stack.store, stack.service, stack.scheduler)

    def as_user(person) -> httpx2.AsyncClient:
        app.dependency_overrides[current_user] = lambda: person
        return httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app), base_url="http://ved.test"
        )

    as_user.stack = stack
    yield as_user
    app.dependency_overrides.pop(current_user, None)
    app.state.briefing = previous


async def test_the_settings_endpoint_returns_defaults(api, user):
    response = await api(user).get("/briefing/settings")

    assert response.status_code == 200
    assert response.json() == {
        "enabled": False,
        "send_at": "07:30",
        "birthday_alerts": True,
        "timezone": "Asia/Kolkata",
    }


async def test_the_settings_endpoint_saves_changes(api, user, other_user):
    client = api(user)

    response = await client.put(
        "/briefing/settings",
        json={"enabled": True, "send_at": "06:45", "birthday_alerts": False},
    )

    assert response.status_code == 200
    assert response.json()["enabled"] is True
    assert response.json()["send_at"] == "06:45"
    assert response.json()["birthday_alerts"] is False
    assert (await client.get("/briefing/settings")).json()["send_at"] == "06:45"
    assert (await api(other_user).get("/briefing/settings")).json()["enabled"] is False


async def test_a_partial_update_keeps_the_rest(api, user):
    client = api(user)
    await client.put("/briefing/settings", json={"send_at": "08:10"})

    response = await client.put("/briefing/settings", json={"enabled": True})

    assert response.json()["send_at"] == "08:10"
    assert response.json()["enabled"] is True


async def test_seconds_in_the_time_are_dropped(api, user):
    response = await api(user).put("/briefing/settings", json={"send_at": "06:45:30"})

    assert response.json()["send_at"] == "06:45"


@pytest.mark.parametrize("bad_time", ["25:00", "7.30", "soon", 730])
async def test_a_bad_time_is_rejected(api, user, bad_time):
    response = await api(user).put("/briefing/settings", json={"send_at": bad_time})

    assert response.status_code == 422


async def test_send_now_delivers_immediately_without_using_up_the_day(
    api, session_factory, user
):
    client = api(user)
    await client.put("/briefing/settings", json={"enabled": True})

    response = await client.post("/briefing/send")

    body = response.json()
    assert response.status_code == 200
    assert body["devices_reached"] == 1
    (conversation,) = await conversations_of(session_factory, user)
    assert str(conversation.id) == body["conversation_id"]
    async with session_factory() as session:
        row = await session.get(BriefingSettings, user.id)
    assert row.last_briefing_on is None


async def test_send_now_works_even_when_the_briefing_is_off(api, user):
    response = await api(user).post("/briefing/send")

    assert response.status_code == 200


async def test_send_now_only_reaches_the_caller(api, user, other_user):
    response = await api(other_user).post("/briefing/send")

    assert response.status_code == 200
    assert response.json()["devices_reached"] == 1
    assert [who for who, _ in api.stack.push.sent] == [other_user.id]
