import uuid
from dataclasses import dataclass
from datetime import date, datetime, time
from zoneinfo import ZoneInfo

from sqlalchemy import or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from ved_db import DEFAULT_BRIEFING_TIME, BriefingSettings

from ved_backend.briefing.schedule import due_briefing_day


@dataclass(frozen=True)
class BriefingPreferences:
    enabled: bool = False
    send_at: time = DEFAULT_BRIEFING_TIME
    birthday_alerts: bool = True


@dataclass(frozen=True)
class DueBriefing:
    user_id: uuid.UUID
    day: date


def preferences_of(row: BriefingSettings) -> BriefingPreferences:
    return BriefingPreferences(
        enabled=row.enabled, send_at=row.send_at, birthday_alerts=row.birthday_alerts
    )


class BriefingSettingsStore:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def get(self, user_id: uuid.UUID) -> BriefingPreferences:
        async with self._session_factory() as session:
            row = await session.get(BriefingSettings, user_id)
            return BriefingPreferences() if row is None else preferences_of(row)

    async def update(
        self,
        user_id: uuid.UUID,
        *,
        enabled: bool | None = None,
        send_at: time | None = None,
        birthday_alerts: bool | None = None,
    ) -> BriefingPreferences:
        changes = {
            column: value
            for column, value in (
                ("enabled", enabled),
                ("send_at", send_at),
                ("birthday_alerts", birthday_alerts),
            )
            if value is not None
        }
        statement = insert(BriefingSettings).values(user_id=user_id, **changes)
        if changes:
            statement = statement.on_conflict_do_update(
                index_elements=[BriefingSettings.user_id], set_=changes
            )
        else:
            statement = statement.on_conflict_do_nothing(
                index_elements=[BriefingSettings.user_id]
            )
        async with self._session_factory() as session:
            await session.execute(statement)
            await session.commit()
        return await self.get(user_id)

    async def due(self, now: datetime, zone: ZoneInfo) -> list[DueBriefing]:
        async with self._session_factory() as session:
            rows = await session.scalars(
                select(BriefingSettings).where(BriefingSettings.enabled.is_(True))
            )
            candidates = list(rows)
        due = []
        for row in candidates:
            day = due_briefing_day(now, row.send_at, zone)
            if day is None:
                continue
            if row.last_briefing_on is not None and row.last_briefing_on >= day:
                continue
            due.append(DueBriefing(user_id=row.user_id, day=day))
        return due

    async def claim(self, user_id: uuid.UUID, day: date) -> bool:
        async with self._session_factory() as session:
            claimed = await session.scalar(
                update(BriefingSettings)
                .where(
                    BriefingSettings.user_id == user_id,
                    BriefingSettings.enabled.is_(True),
                    or_(
                        BriefingSettings.last_briefing_on.is_(None),
                        BriefingSettings.last_briefing_on < day,
                    ),
                )
                .values(last_briefing_on=day)
                .returning(BriefingSettings.user_id)
            )
            await session.commit()
            return claimed is not None

    async def release(self, user_id: uuid.UUID, day: date) -> None:
        async with self._session_factory() as session:
            await session.execute(
                update(BriefingSettings)
                .where(
                    BriefingSettings.user_id == user_id,
                    BriefingSettings.last_briefing_on == day,
                )
                .values(last_briefing_on=None)
            )
            await session.commit()

    async def birthday_alerts_off(self, user_ids: list[uuid.UUID]) -> set[uuid.UUID]:
        if not user_ids:
            return set()
        async with self._session_factory() as session:
            rows = await session.scalars(
                select(BriefingSettings.user_id).where(
                    BriefingSettings.user_id.in_(user_ids),
                    BriefingSettings.birthday_alerts.is_(False),
                )
            )
            return set(rows)
