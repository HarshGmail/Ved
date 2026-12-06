import logging
import uuid
from datetime import date, datetime, time
from zoneinfo import ZoneInfo

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from ved_db import FamilyBirthdayAlert, User, birthday_in

from ved_backend.briefing.phrases import BIRTHDAY_ALERT, BIRTHDAY_GREETING, phrase
from ved_backend.briefing.settings_store import BriefingSettingsStore
from ved_backend.family import FamilyDirectory, FamilyPerson
from ved_backend.push import Notification, PushService

logger = logging.getLogger(__name__)

ALERT_TIME = time(9, 0)
ALERT_TITLE = "Ved"
ALERT_TAG = "family-birthday"
HOME_URL = "/"


def has_birthday_on(person: FamilyPerson, today: date) -> bool:
    month_day = person.birth_month_day
    return month_day is not None and birthday_in(today.year, *month_day) == today


def message_for(celebrant: FamilyPerson, recipient: FamilyPerson) -> str:
    if celebrant.id == recipient.id:
        return phrase(BIRTHDAY_GREETING, recipient.language).format(name=recipient.name)
    return phrase(BIRTHDAY_ALERT, recipient.language).format(name=celebrant.name)


class FamilyBirthdayAlerts:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        push: PushService,
        family: FamilyDirectory,
        settings_store: BriefingSettingsStore,
        *,
        timezone: str,
        alert_time: time = ALERT_TIME,
    ) -> None:
        self._session_factory = session_factory
        self._push = push
        self._family = family
        self._settings_store = settings_store
        self._zone = ZoneInfo(timezone)
        self._alert_time = alert_time

    async def run(self, now: datetime) -> int:
        local = now.astimezone(self._zone)
        if local.time() < self._alert_time or not self._push.configured:
            return 0
        family = await self._family.current()
        celebrants = [
            person for person in family.people if has_birthday_on(person, local.date())
        ]
        if not celebrants:
            return 0

        recipients = await self._recipients(
            [person for person in family.people if person.email]
        )
        opted_out = await self._settings_store.birthday_alerts_off(
            [user_id for _, user_id in recipients]
        )
        sent = 0
        for celebrant in celebrants:
            for person, user_id in recipients:
                is_celebrant = person.id == celebrant.id
                if user_id in opted_out and not is_celebrant:
                    continue
                sent += await self._notify(user_id, celebrant, person, local.year)
        return sent

    async def _recipients(
        self, people: list[FamilyPerson]
    ) -> list[tuple[FamilyPerson, uuid.UUID]]:
        async with self._session_factory() as session:
            rows = await session.execute(
                select(User.email, User.id).where(
                    User.email.in_([person.email for person in people])
                )
            )
            ids = {email: user_id for email, user_id in rows}
        return [(person, ids[person.email]) for person in people if person.email in ids]

    async def _notify(
        self,
        user_id: uuid.UUID,
        celebrant: FamilyPerson,
        recipient: FamilyPerson,
        year: int,
    ) -> int:
        if await self._push.subscription_count(user_id) == 0:
            return 0
        claim = await self._claim(user_id, celebrant.id, year)
        if claim is None:
            return 0
        try:
            report = await self._push.send(
                user_id,
                Notification(
                    title=ALERT_TITLE,
                    body=message_for(celebrant, recipient),
                    tag=ALERT_TAG,
                    url=HOME_URL,
                ),
            )
        except Exception:
            logger.exception("Family birthday push failed")
            await self._release(claim)
            return 0
        if report.reached_anyone:
            return 1
        await self._release(claim)
        return 0

    async def _claim(
        self, user_id: uuid.UUID, family_person_id: str, year: int
    ) -> uuid.UUID | None:
        async with self._session_factory() as session:
            claimed = await session.scalar(
                insert(FamilyBirthdayAlert)
                .values(user_id=user_id, family_person_id=family_person_id, year=year)
                .on_conflict_do_nothing(
                    constraint="uq_family_birthday_alerts_user_person_year"
                )
                .returning(FamilyBirthdayAlert.id)
            )
            await session.commit()
            return claimed

    async def _release(self, claim_id: uuid.UUID) -> None:
        async with self._session_factory() as session:
            await session.execute(
                delete(FamilyBirthdayAlert).where(FamilyBirthdayAlert.id == claim_id)
            )
            await session.commit()
