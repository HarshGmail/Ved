import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from ved_db import CUSTOM_VOICE_GENDERS, CUSTOM_VOICE_NAME_MAX_LENGTH, CustomVoice

CUSTOM_VOICE_PREFIX = "custom:"
CUSTOM_VOICE_LIMIT = 20
CUSTOM_VOICE_LANGUAGE = "any"


class CustomVoiceNotFoundError(LookupError):
    pass


class CustomVoiceNameTakenError(ValueError):
    pass


class CustomVoiceLimitError(ValueError):
    pass


@dataclass(frozen=True)
class CustomVoiceEntry:
    id: uuid.UUID
    name: str
    gender: str
    duration_seconds: float
    created_at: datetime


def parse_custom_voice(voice: str) -> uuid.UUID | None:
    if not voice.startswith(CUSTOM_VOICE_PREFIX):
        return None
    try:
        return uuid.UUID(voice.removeprefix(CUSTOM_VOICE_PREFIX))
    except ValueError:
        return None


def clean_custom_voice_name(raw: str) -> str | None:
    name = " ".join(raw.split())
    if not name or len(name) > CUSTOM_VOICE_NAME_MAX_LENGTH:
        return None
    return name


def is_custom_voice_gender(value: str) -> bool:
    return value in CUSTOM_VOICE_GENDERS


def entry_from(row: CustomVoice) -> CustomVoiceEntry:
    return CustomVoiceEntry(
        id=row.id,
        name=row.name,
        gender=row.gender,
        duration_seconds=float(row.duration_seconds),
        created_at=row.created_at,
    )


class CustomVoiceStore:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def list(self, user_id: uuid.UUID) -> list[CustomVoiceEntry]:
        async with self._session_factory() as session:
            rows = await session.scalars(
                select(CustomVoice)
                .where(CustomVoice.user_id == user_id)
                .order_by(CustomVoice.created_at, CustomVoice.id)
            )
            return [entry_from(row) for row in rows]

    async def get(self, user_id: uuid.UUID, voice_id: uuid.UUID) -> CustomVoiceEntry:
        async with self._session_factory() as session:
            row = await session.scalar(
                select(CustomVoice).where(
                    CustomVoice.id == voice_id, CustomVoice.user_id == user_id
                )
            )
            if row is None:
                raise CustomVoiceNotFoundError(voice_id)
            return entry_from(row)

    async def check_can_add(self, user_id: uuid.UUID, name: str) -> None:
        existing = await self.list(user_id)
        if len(existing) >= CUSTOM_VOICE_LIMIT:
            raise CustomVoiceLimitError(CUSTOM_VOICE_LIMIT)
        if any(entry.name == name for entry in existing):
            raise CustomVoiceNameTakenError(name)

    async def create(
        self,
        user_id: uuid.UUID,
        voice_id: uuid.UUID,
        name: str,
        gender: str,
        duration_seconds: float,
    ) -> CustomVoiceEntry:
        async with self._session_factory() as session:
            row = CustomVoice(
                id=voice_id,
                user_id=user_id,
                name=name,
                gender=gender,
                duration_seconds=duration_seconds,
            )
            session.add(row)
            try:
                await session.commit()
            except IntegrityError as error:
                raise CustomVoiceNameTakenError(name) from error
            await session.refresh(row)
            return entry_from(row)

    async def delete(self, user_id: uuid.UUID, voice_id: uuid.UUID) -> None:
        async with self._session_factory() as session:
            deleted = await session.scalar(
                delete(CustomVoice)
                .where(CustomVoice.id == voice_id, CustomVoice.user_id == user_id)
                .returning(CustomVoice.id)
            )
            if deleted is None:
                raise CustomVoiceNotFoundError(voice_id)
            await session.commit()
