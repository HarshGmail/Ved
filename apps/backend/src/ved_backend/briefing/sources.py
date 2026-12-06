from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from ved_db import Person, Reminder, birthday_in

from ved_backend.briefing.content import (
    BriefingContext,
    BriefingSection,
    one_line,
    section_of,
)
from ved_backend.briefing.remote import HOME_ADMIN, RemoteTools
from ved_backend.family import FamilyPerson
from ved_backend.scheduler import describe
from ved_backend.tools.toolbox import PLAN

BIRTHDAY_LOOKAHEAD_DAYS = 7
DEPLOY_LOOKBACK = timedelta(days=1)
BIRTHDAY_KIND = "birthday"
DEPLOY_TIME_FORMAT = "%Y-%m-%d %H:%M"
CHECKLIST_PREVIEW_LIMIT = 5
HOURS_PER_DAY = 24
SECONDS_PER_HOUR = 3600
SELF_SUBJECT = "Your birthday"


def listed(payload: Any, key: str | None = None) -> list[dict]:
    items = payload if key is None else payload.get(key, [])
    return [item for item in items if isinstance(item, dict)]


def open_checklist_items(task: dict) -> list[str]:
    checklist = task.get("checklist") or []
    return [
        one_line(item.get("text", ""))
        for item in checklist
        if isinstance(item, dict) and not item.get("done") and item.get("text")
    ][:CHECKLIST_PREVIEW_LIMIT]


def task_line(task: dict, today: date) -> str | None:
    due = task.get("dueDate")
    title = one_line(task.get("title", ""))
    if not title or not isinstance(due, str) or due > today.isoformat():
        return None
    line = title
    if task.get("dueTime"):
        line += f" at {task['dueTime']}"
    if due < today.isoformat():
        line += f" (overdue, was due {due})"
    items = open_checklist_items(task)
    if items:
        line += f"; checklist: {', '.join(items)}"
    return line


class PlanTasksSource:
    name = "plan-tasks"

    def __init__(self, remote: RemoteTools) -> None:
        self._remote = remote

    async def gather(self, context: BriefingContext) -> BriefingSection | None:
        payload = await self._remote.call(context.user.id, PLAN, "list_my_tasks")
        lines = [task_line(task, context.today) for task in listed(payload)]
        return section_of("Tasks due today", [line for line in lines if line])


def reminder_line(reminder: dict, today: date) -> str | None:
    occurrence = reminder.get("occurrence")
    headline = one_line(reminder.get("headline", ""))
    if not headline or not isinstance(occurrence, dict):
        return None
    if reminder.get("kind") == BIRTHDAY_KIND:
        return None
    overdue = bool(reminder.get("overdue"))
    if occurrence.get("day") != today.isoformat() and not overdue:
        return None
    line = headline
    if occurrence.get("time"):
        line += f" at {occurrence['time']}"
    if overdue:
        line += f" (missed, was due {occurrence.get('day')})"
    return line


class PlanRemindersSource:
    name = "plan-reminders"

    def __init__(self, remote: RemoteTools) -> None:
        self._remote = remote

    async def gather(self, context: BriefingContext) -> BriefingSection | None:
        payload = await self._remote.call(context.user.id, PLAN, "my_due_reminders")
        lines = [reminder_line(reminder, context.today) for reminder in listed(payload)]
        return section_of("Plan reminders", [line for line in lines if line])


class OwnRemindersSource:
    name = "own-reminders"

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def gather(self, context: BriefingContext) -> BriefingSection | None:
        start = datetime.combine(context.today, time.min, context.zone)
        end = datetime.combine(
            context.today + timedelta(days=1), time.min, context.zone
        )
        async with self._session_factory() as session:
            rows = await session.scalars(
                select(Reminder)
                .where(
                    Reminder.user_id == context.user.id,
                    Reminder.person_id.is_(None),
                    Reminder.completed_at.is_(None),
                    Reminder.due_at >= start,
                    Reminder.due_at < end,
                )
                .order_by(Reminder.due_at)
            )
            lines = [one_line(describe(row, context.zone)) for row in rows]
        return section_of("Ved reminders for today", lines)


def days_until(today: date, month: int, day: int) -> tuple[int, date]:
    upcoming = birthday_in(today.year, month, day)
    if upcoming < today:
        upcoming = birthday_in(today.year + 1, month, day)
    return (upcoming - today).days, upcoming


def when_phrase(days_left: int, on: date) -> str:
    if days_left == 0:
        return "today"
    if days_left == 1:
        return "tomorrow"
    return f"in {days_left} days ({on.strftime('%a %-d %b')})"


def family_birthday(
    person: FamilyPerson, context: BriefingContext
) -> tuple[int, str] | None:
    month_day = person.birth_month_day
    if month_day is None:
        return None
    days_left, on = days_until(context.today, *month_day)
    if days_left > BIRTHDAY_LOOKAHEAD_DAYS:
        return None
    is_you = context.person is not None and context.person.id == person.id
    subject = SELF_SUBJECT if is_you else f"{person.name}'s birthday"
    return days_left, f"{subject} is {when_phrase(days_left, on)}"


def own_person_birthday(person: Person, today: date) -> tuple[int, str] | None:
    if person.birth_month is None or person.birth_day is None:
        return None
    days_left, on = days_until(today, person.birth_month, person.birth_day)
    if days_left > BIRTHDAY_LOOKAHEAD_DAYS:
        return None
    line = f"{person.name}'s birthday is {when_phrase(days_left, on)}"
    age = person.age_on(on)
    return days_left, line if age is None else f"{line}, turning {age}"


def known_names(context: BriefingContext) -> set[str]:
    return {
        name.casefold()
        for person in context.family.people
        for name in (person.name, *person.aliases)
    }


class BirthdaysSource:
    name = "birthdays"

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def gather(self, context: BriefingContext) -> BriefingSection | None:
        entries = [
            entry
            for person in context.family.people
            if (entry := family_birthday(person, context)) is not None
        ]
        async with self._session_factory() as session:
            people = await session.scalars(
                select(Person).where(
                    Person.user_id == context.user.id, Person.birth_month.is_not(None)
                )
            )
            already_listed = known_names(context)
            entries += [
                entry
                for person in people
                if person.name.casefold() not in already_listed
                and (entry := own_person_birthday(person, context.today)) is not None
            ]
        entries.sort(key=lambda entry: entry[0])
        return section_of("Birthdays", [one_line(line) for _, line in entries])


def parse_instant(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        instant = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return instant if instant.tzinfo else instant.replace(tzinfo=UTC)


def counted(amount: int, unit: str) -> str:
    return f"{amount} {unit}{'' if amount == 1 else 's'} ago"


def age_phrase(instant: datetime, now: datetime) -> str:
    hours = max(int((now - instant).total_seconds() // SECONDS_PER_HOUR), 0)
    if hours < HOURS_PER_DAY:
        return counted(hours, "hour")
    return counted(hours // HOURS_PER_DAY, "day")


def machine_line(machine: dict, now: datetime) -> str:
    name = one_line(machine.get("name", "a machine"))
    if machine.get("error"):
        return f"{name} is not reporting ({one_line(machine['error'])})"
    disks = [
        disk["usedPercent"]
        for disk in machine.get("disks") or []
        if isinstance(disk, dict) and isinstance(disk.get("usedPercent"), int | float)
    ]
    line = f"{name} is up"
    if disks:
        line += f", fullest disk {round(max(disks))}% used"
    if "lastBackupAt" in machine:
        backup = parse_instant(machine["lastBackupAt"])
        line += (
            ", no backup recorded"
            if backup is None
            else f", last backup {age_phrase(backup, now)}"
        )
    return line


class MachinesSource:
    name = "home-machines"

    def __init__(self, remote: RemoteTools) -> None:
        self._remote = remote

    async def gather(self, context: BriefingContext) -> BriefingSection | None:
        if not context.is_owner:
            return None
        payload = await self._remote.call(
            context.user.id, HOME_ADMIN, "machines_status"
        )
        machines = listed(payload, "machines")
        now = context.now.astimezone(UTC)
        return section_of(
            "Home server", [machine_line(machine, now) for machine in machines]
        )


class FailedDeploysSource:
    name = "home-deploys"

    def __init__(self, remote: RemoteTools) -> None:
        self._remote = remote

    async def gather(self, context: BriefingContext) -> BriefingSection | None:
        if not context.is_owner:
            return None
        payload = await self._remote.call(context.user.id, HOME_ADMIN, "recent_deploys")
        cutoff = context.now - DEPLOY_LOOKBACK
        lines = [
            f"{one_line(deploy.get('project', 'a deploy'))} failed: "
            f"{one_line(deploy.get('text', ''))}"
            for deploy in listed(payload, "deploys")
            if deploy.get("failed") and deployed_after(deploy, cutoff, context)
        ]
        return section_of("Failed deploys in the last day", lines)


def deployed_after(deploy: dict, cutoff: datetime, context: BriefingContext) -> bool:
    try:
        at = datetime.strptime(str(deploy.get("at")), DEPLOY_TIME_FORMAT)
    except ValueError:
        return False
    return at.replace(tzinfo=context.zone) >= cutoff
