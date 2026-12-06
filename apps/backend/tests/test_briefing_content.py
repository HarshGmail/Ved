import asyncio
import uuid
from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest
from ved_db import User

from briefing_fakes import FakeProvider, FakeRemote
from ved_backend.briefing import content
from ved_backend.briefing.content import (
    BriefingContext,
    BriefingSection,
    gather_sections,
)
from ved_backend.briefing.remote import (
    HOME_ADMIN,
    ConnectionRemoteTools,
    ConnectionUnavailableError,
    ToolNotReadOnlyError,
)
from ved_backend.briefing.sources import (
    FailedDeploysSource,
    MachinesSource,
    PlanRemindersSource,
    PlanTasksSource,
)
from ved_backend.briefing.writer import (
    BRIEFING_SYSTEM_PROMPT,
    BriefingWriter,
    facts_for,
    plain_briefing,
    preview,
)
from ved_backend.family import Family
from ved_backend.llm.base import LLMRequestError
from ved_backend.tools.toolbox import PLAN, RemoteConnection

ZONE = ZoneInfo("Asia/Kolkata")
TODAY = date(2026, 12, 6)
NOW = datetime(2026, 12, 6, 7, 30, tzinfo=ZONE)
USER_ID = uuid.uuid4()


def context(is_owner: bool = False) -> BriefingContext:
    return BriefingContext(
        user=User(id=USER_ID, email="harsh@example.com", name="Harsh"),
        now=NOW,
        today=TODAY,
        zone=ZONE,
        family=Family(),
        person=None,
        is_owner=is_owner,
    )


TASKS = [
    {
        "title": "Pay rent",
        "dueDate": "2026-12-06",
        "dueTime": "10:00",
        "checklist": [
            {"id": "1", "text": "Get cash", "done": False},
            {"id": "2", "text": "Print receipt", "done": True},
        ],
    },
    {"title": "File taxes", "dueDate": "2026-12-04"},
    {"title": "Next week", "dueDate": "2026-12-14"},
    {"title": "Someday", "dueDate": None},
]
REMINDERS = [
    {
        "headline": "Take tablet",
        "kind": "tablet",
        "overdue": False,
        "occurrence": {"day": "2026-12-06", "time": "08:00", "key": "k1"},
    },
    {
        "headline": "Missed dose",
        "kind": "tablet",
        "overdue": True,
        "occurrence": {"day": "2026-12-05", "time": None, "key": "k2"},
    },
    {
        "headline": "Amma's birthday",
        "kind": "birthday",
        "overdue": False,
        "occurrence": {"day": "2026-12-06", "time": None, "key": "k3"},
    },
    {
        "headline": "Anniversary soon",
        "kind": "anniversary",
        "overdue": False,
        "occurrence": {"day": "2026-12-08", "time": None, "key": "k4"},
    },
]


async def test_plan_tasks_keep_what_is_due_today_or_overdue():
    remote = FakeRemote({(PLAN, "list_my_tasks"): TASKS})

    section = await PlanTasksSource(remote).gather(context())

    assert section.lines == (
        "Pay rent at 10:00; checklist: Get cash",
        "File taxes (overdue, was due 2026-12-04)",
    )
    assert remote.calls == [(PLAN, "list_my_tasks")]


async def test_plan_tasks_with_nothing_due_leave_no_section():
    remote = FakeRemote({(PLAN, "list_my_tasks"): [TASKS[2], TASKS[3]]})

    assert await PlanTasksSource(remote).gather(context()) is None


async def test_plan_reminders_keep_today_and_missed_but_not_birthdays():
    remote = FakeRemote({(PLAN, "my_due_reminders"): REMINDERS})

    section = await PlanRemindersSource(remote).gather(context())

    assert section.lines == (
        "Take tablet at 08:00",
        "Missed dose (missed, was due 2026-12-05)",
    )


async def test_machines_are_summarised_for_the_owner():
    payload = {
        "machines": [
            {
                "name": "noddy",
                "disks": [
                    {"mount": "/", "totalGb": 100, "usedPercent": 41},
                    {"mount": "/data", "totalGb": 500, "usedPercent": 78.4},
                ],
            },
            {
                "name": "pingu",
                "disks": [],
                "lastBackupAt": "2026-12-05T01:30:00Z",
            },
            {"name": "backup-hours", "lastBackupAt": "2026-12-05T20:30:00+00:00"},
            {"name": "ghost", "error": "not checked yet"},
        ]
    }
    remote = FakeRemote({(HOME_ADMIN, "machines_status"): payload})

    section = await MachinesSource(remote).gather(context(is_owner=True))

    assert section.lines == (
        "noddy is up, fullest disk 78% used",
        "pingu is up, last backup 1 day ago",
        "backup-hours is up, last backup 5 hours ago",
        "ghost is not reporting (not checked yet)",
    )


async def test_a_machine_with_no_backup_says_so():
    payload = {"machines": [{"name": "pingu", "disks": [], "lastBackupAt": None}]}
    remote = FakeRemote({(HOME_ADMIN, "machines_status"): payload})

    section = await MachinesSource(remote).gather(context(is_owner=True))

    assert section.lines == ("pingu is up, no backup recorded",)


async def test_home_sources_never_call_out_for_anyone_but_the_owner():
    remote = FakeRemote()

    assert await MachinesSource(remote).gather(context(is_owner=False)) is None
    assert await FailedDeploysSource(remote).gather(context(is_owner=False)) is None
    assert remote.calls == []


async def test_only_failed_deploys_from_the_last_day_are_reported():
    payload = {
        "deploys": [
            {
                "at": "2026-12-06 02:10",
                "project": "ved",
                "text": "FAILED build",
                "failed": True,
            },
            {
                "at": "2026-12-06 03:00",
                "project": "snappy",
                "text": "ok",
                "failed": False,
            },
            {
                "at": "2026-12-04 02:10",
                "project": "old",
                "text": "FAILED",
                "failed": True,
            },
            {"at": "garbled", "project": "bad", "text": "FAILED", "failed": True},
        ]
    }
    remote = FakeRemote({(HOME_ADMIN, "recent_deploys"): payload})

    section = await FailedDeploysSource(remote).gather(context(is_owner=True))

    assert section.lines == ("ved failed: FAILED build",)


async def test_no_failed_deploys_leave_no_section():
    payload = {
        "deploys": [
            {"at": "2026-12-06 03:00", "project": "x", "text": "ok", "failed": False}
        ]
    }
    remote = FakeRemote({(HOME_ADMIN, "recent_deploys"): payload})

    assert await FailedDeploysSource(remote).gather(context(is_owner=True)) is None


class Fixed:
    def __init__(self, name: str, section=None, error: Exception | None = None):
        self.name = name
        self._section = section
        self._error = error

    async def gather(self, context):
        if self._error is not None:
            raise self._error
        return self._section


async def test_a_failing_source_is_simply_left_out():
    keeper = BriefingSection("Good", ("a",))
    sources = [
        Fixed("broken", error=RuntimeError("boom")),
        Fixed("missing", error=ConnectionUnavailableError(PLAN)),
        Fixed("empty"),
        Fixed("fine", section=keeper),
    ]

    assert await gather_sections(sources, context()) == [keeper]


async def test_a_hanging_source_is_cut_off(monkeypatch):
    monkeypatch.setattr(content, "SOURCE_TIMEOUT_SECONDS", 0.05)

    class Hangs:
        name = "hangs"

        async def gather(self, context):
            await asyncio.sleep(5)

    keeper = BriefingSection("Good", ("a",))

    sections = await gather_sections(
        [Hangs(), Fixed("fine", section=keeper)], context()
    )

    assert sections == [keeper]


class FakeConnections:
    def __init__(self, *connections: RemoteConnection) -> None:
        self.connections = list(connections)

    async def __call__(self, user_id):
        return list(self.connections)


async def test_remote_tools_refuse_anything_off_the_read_only_list():
    remote = ConnectionRemoteTools(FakeConnections())

    with pytest.raises(ToolNotReadOnlyError):
        await remote.call(USER_ID, PLAN, "create_task", {})
    with pytest.raises(ToolNotReadOnlyError):
        await remote.call(USER_ID, "elsewhere", "list_my_tasks")


async def test_remote_tools_report_a_missing_connection():
    remote = ConnectionRemoteTools(FakeConnections())

    with pytest.raises(ConnectionUnavailableError):
        await remote.call(USER_ID, PLAN, "list_my_tasks")


async def test_writer_makes_one_call_with_the_facts():
    provider = FakeProvider("Good morning Harsh, pay rent today.")
    sections = [BriefingSection("Tasks due today", ("Pay rent",))]

    text = await BriefingWriter(provider).write(
        name="Harsh", language="te", today=TODAY, sections=sections
    )

    assert text == "Good morning Harsh, pay rent today."
    assert len(provider.requests) == 1
    request = provider.requests[0]
    assert request["system"] == BRIEFING_SYSTEM_PROMPT
    assert request["tools"] == []
    facts = request["messages"][0].text
    assert "Person: Harsh" in facts
    assert "Sunday 6 December 2026" in facts
    assert "Write in: Telugu, in Telugu script" in facts
    assert "- Pay rent" in facts


async def test_writer_defaults_to_english_for_an_unknown_language():
    provider = FakeProvider()

    await BriefingWriter(provider).write(
        name=None,
        language="fr",
        today=TODAY,
        sections=[BriefingSection("Birthdays", ("Ravi's birthday is today",))],
    )

    assert "Write in: English" in provider.requests[0]["messages"][0].text


async def test_writer_skips_the_model_when_there_is_nothing_to_say():
    provider = FakeProvider()

    text = await BriefingWriter(provider).write(
        name="Harsh", language="hi", today=TODAY, sections=[]
    )

    assert provider.requests == []
    assert text == "आज आपकी सूची में कुछ नहीं है। आपका दिन शुभ हो!"


async def test_writer_falls_back_to_the_plain_facts_when_the_model_fails():
    provider = FakeProvider()
    provider.error = LLMRequestError("model is down")
    sections = [
        BriefingSection("Tasks due today", ("Pay rent", "Call Amma")),
        BriefingSection("Birthdays", ("Ravi's birthday is tomorrow",)),
    ]

    text = await BriefingWriter(provider).write(
        name="Harsh", language="en", today=TODAY, sections=sections
    )

    assert text == plain_briefing(sections)
    assert text == (
        "Tasks due today: Pay rent; Call Amma.\nBirthdays: Ravi's birthday is tomorrow."
    )


async def test_writer_falls_back_when_the_model_returns_nothing():
    provider = FakeProvider("   ")
    sections = [BriefingSection("Birthdays", ("Ravi's birthday is today",))]

    text = await BriefingWriter(provider).write(
        name="Harsh", language="en", today=TODAY, sections=sections
    )

    assert text == plain_briefing(sections)


def test_the_facts_list_every_section():
    facts = facts_for(
        "Harsh",
        "en",
        TODAY,
        [BriefingSection("A", ("one", "two")), BriefingSection("B", ("three",))],
    )

    assert facts.endswith("A:\n- one\n- two\n\nB:\n- three")


def test_a_long_briefing_previews_on_a_word_boundary():
    text = "word " * 100

    shown = preview(text)

    assert shown.endswith("word…")
    assert len(shown) <= 141


def test_a_short_briefing_previews_whole():
    assert preview("Good  morning\nHarsh") == "Good morning Harsh"
