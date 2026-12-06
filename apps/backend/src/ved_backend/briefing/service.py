import asyncio
import logging
import uuid
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from ved_db import Conversation, ConversationMessage, User

from ved_backend.briefing.content import (
    BriefingContext,
    BriefingSource,
    gather_sections,
)
from ved_backend.briefing.phrases import greeting_title
from ved_backend.briefing.writer import BriefingWriter, preview
from ved_backend.checkins import CONVERSATION_URL_TEMPLATE
from ved_backend.family import FamilyDirectory
from ved_backend.push import Notification, PushService

logger = logging.getLogger(__name__)

BRIEFING_AUTHOR = "ved-briefing"
BRIEFING_TAG = "briefing"
TITLE_DATE_FORMAT = "%-d %b %Y"
TITLE_TEMPLATE = "Briefing — {date}"


class UnknownUserError(LookupError):
    pass


@dataclass(frozen=True)
class BriefingResult:
    conversation_id: uuid.UUID
    devices_reached: int


class BriefingService:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        push: PushService,
        family: FamilyDirectory,
        writer: BriefingWriter,
        sources: Sequence[BriefingSource],
        *,
        timezone: str,
        owner_email: str,
    ) -> None:
        self._session_factory = session_factory
        self._push = push
        self._family = family
        self._writer = writer
        self._sources = tuple(sources)
        self._zone = ZoneInfo(timezone)
        self._owner_email = owner_email
        self._locks: defaultdict[uuid.UUID, asyncio.Lock] = defaultdict(asyncio.Lock)

    async def deliver(
        self, user_id: uuid.UUID, now: datetime | None = None
    ) -> BriefingResult:
        moment = (now or datetime.now(UTC)).astimezone(self._zone)
        async with self._locks[user_id]:
            user = await self._user(user_id)
            context = await self._context(user, moment)
            sections = await gather_sections(self._sources, context)
            text = await self._writer.write(
                name=context.name,
                language=context.language,
                today=context.today,
                sections=sections,
            )
            conversation_id = await self._save(user_id, context, text)
            reached = await self._push_out(user_id, context, text, conversation_id)
            return BriefingResult(conversation_id, reached)

    async def _user(self, user_id: uuid.UUID) -> User:
        async with self._session_factory() as session:
            user = await session.get(User, user_id)
        if user is None:
            raise UnknownUserError(user_id)
        return user

    async def _context(self, user: User, moment: datetime) -> BriefingContext:
        family = await self._family.current()
        return BriefingContext(
            user=user,
            now=moment,
            today=moment.date(),
            zone=self._zone,
            family=family,
            person=family.person_for_email(user.email),
            is_owner=user.email == self._owner_email,
        )

    async def _save(
        self, user_id: uuid.UUID, context: BriefingContext, text: str
    ) -> uuid.UUID:
        title = TITLE_TEMPLATE.format(date=context.today.strftime(TITLE_DATE_FORMAT))
        conversation = Conversation(user_id=user_id, title=title)
        conversation.messages.append(
            ConversationMessage(role="assistant", text=text, model=BRIEFING_AUTHOR)
        )
        async with self._session_factory() as session:
            session.add(conversation)
            await session.commit()
        return conversation.id

    async def _push_out(
        self,
        user_id: uuid.UUID,
        context: BriefingContext,
        text: str,
        conversation_id: uuid.UUID,
    ) -> int:
        if not self._push.configured:
            return 0
        notification = Notification(
            title=greeting_title(context.name, context.language),
            body=preview(text),
            tag=BRIEFING_TAG,
            url=CONVERSATION_URL_TEMPLATE.format(conversation_id=conversation_id),
        )
        try:
            report = await self._push.send(user_id, notification)
        except Exception:
            logger.exception("Briefing push failed")
            return 0
        return report.sent
