import asyncio
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Protocol
from zoneinfo import ZoneInfo

from ved_db import User

from ved_backend.briefing.remote import ConnectionUnavailableError
from ved_backend.family import Family, FamilyPerson

logger = logging.getLogger(__name__)

SOURCE_TIMEOUT_SECONDS = 30.0
LINE_MAX_LENGTH = 200
SECTION_MAX_LINES = 8


@dataclass(frozen=True)
class BriefingContext:
    user: User
    now: datetime
    today: date
    zone: ZoneInfo
    family: Family
    person: FamilyPerson | None
    is_owner: bool

    @property
    def name(self) -> str | None:
        if self.person is not None:
            return self.person.name
        return self.user.name or None

    @property
    def language(self) -> str | None:
        return None if self.person is None else self.person.language


@dataclass(frozen=True)
class BriefingSection:
    heading: str
    lines: tuple[str, ...]


class BriefingSource(Protocol):
    name: str

    async def gather(self, context: BriefingContext) -> BriefingSection | None: ...


def one_line(value: object, limit: int = LINE_MAX_LENGTH) -> str:
    return " ".join(str(value).split())[:limit]


def section_of(heading: str, lines: Sequence[str]) -> BriefingSection | None:
    kept = tuple(lines[:SECTION_MAX_LINES])
    return BriefingSection(heading, kept) if kept else None


async def gather_one(
    source: BriefingSource, context: BriefingContext
) -> BriefingSection | None:
    try:
        async with asyncio.timeout(SOURCE_TIMEOUT_SECONDS):
            return await source.gather(context)
    except ConnectionUnavailableError:
        return None
    except Exception as error:
        logger.warning(
            "Briefing source %s left out (%s)", source.name, type(error).__name__
        )
        return None


async def gather_sections(
    sources: Sequence[BriefingSource], context: BriefingContext
) -> list[BriefingSection]:
    gathered = await asyncio.gather(
        *(gather_one(source, context) for source in sources)
    )
    return [section for section in gathered if section is not None]
