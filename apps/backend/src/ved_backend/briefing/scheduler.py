import asyncio
import logging
from contextlib import suppress
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from ved_backend.briefing.birthday_alerts import FamilyBirthdayAlerts
from ved_backend.briefing.service import BriefingService
from ved_backend.briefing.settings_store import BriefingSettingsStore

logger = logging.getLogger(__name__)


class BriefingScheduler:
    def __init__(
        self,
        settings_store: BriefingSettingsStore,
        service: BriefingService,
        birthday_alerts: FamilyBirthdayAlerts,
        *,
        timezone: str,
        poll_seconds: float,
    ) -> None:
        self._settings_store = settings_store
        self._service = service
        self._birthday_alerts = birthday_alerts
        self._zone = ZoneInfo(timezone)
        self._poll_seconds = poll_seconds
        self._task: asyncio.Task | None = None

    def start(self) -> None:
        if self._task is not None:
            return
        self._task = asyncio.create_task(self._run(), name="briefing-scheduler")
        logger.info("Briefing scheduler polling every %ss", self._poll_seconds)

    async def stop(self) -> None:
        if self._task is None:
            return
        self._task.cancel()
        with suppress(asyncio.CancelledError):
            await self._task
        self._task = None

    async def _run(self) -> None:
        while True:
            try:
                await self.tick()
            except Exception:
                logger.exception("Briefing scheduler tick failed")
            await asyncio.sleep(self._poll_seconds)

    async def tick(self, now: datetime | None = None) -> int:
        moment = now or datetime.now(UTC)
        await self._send_birthday_alerts(moment)
        return await self._send_briefings(moment)

    async def _send_birthday_alerts(self, now: datetime) -> None:
        try:
            sent = await self._birthday_alerts.run(now)
        except Exception:
            logger.exception("Family birthday alerts failed")
            return
        if sent:
            logger.info("Sent %d family birthday notifications", sent)

    async def _send_briefings(self, now: datetime) -> int:
        sent = 0
        for due in await self._settings_store.due(now, self._zone):
            if not await self._settings_store.claim(due.user_id, due.day):
                continue
            try:
                await self._service.deliver(due.user_id, now)
            except Exception:
                logger.exception("Briefing failed, will retry while it is still due")
                await self._settings_store.release(due.user_id, due.day)
                continue
            sent += 1
        return sent
