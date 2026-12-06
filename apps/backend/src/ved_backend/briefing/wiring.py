from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ved_backend.briefing.birthday_alerts import FamilyBirthdayAlerts
from ved_backend.briefing.content import BriefingSource
from ved_backend.briefing.remote import RemoteTools
from ved_backend.briefing.scheduler import BriefingScheduler
from ved_backend.briefing.service import BriefingService
from ved_backend.briefing.settings_store import BriefingSettingsStore
from ved_backend.briefing.sources import (
    BirthdaysSource,
    FailedDeploysSource,
    MachinesSource,
    OwnRemindersSource,
    PlanRemindersSource,
    PlanTasksSource,
)
from ved_backend.briefing.writer import BriefingWriter
from ved_backend.family import FamilyDirectory
from ved_backend.llm.base import LLMProvider
from ved_backend.push import PushService


@dataclass(frozen=True)
class Briefing:
    settings_store: BriefingSettingsStore
    service: BriefingService
    scheduler: BriefingScheduler


def default_sources(
    session_factory: async_sessionmaker[AsyncSession], remote: RemoteTools
) -> list[BriefingSource]:
    return [
        PlanTasksSource(remote),
        PlanRemindersSource(remote),
        OwnRemindersSource(session_factory),
        BirthdaysSource(session_factory),
        MachinesSource(remote),
        FailedDeploysSource(remote),
    ]


def build_briefing(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    push: PushService,
    family: FamilyDirectory,
    provider: LLMProvider,
    remote: RemoteTools,
    timezone: str,
    owner_email: str,
    poll_seconds: float,
) -> Briefing:
    settings_store = BriefingSettingsStore(session_factory)
    service = BriefingService(
        session_factory,
        push,
        family,
        BriefingWriter(provider),
        default_sources(session_factory, remote),
        timezone=timezone,
        owner_email=owner_email,
    )
    alerts = FamilyBirthdayAlerts(
        session_factory, push, family, settings_store, timezone=timezone
    )
    scheduler = BriefingScheduler(
        settings_store, service, alerts, timezone=timezone, poll_seconds=poll_seconds
    )
    return Briefing(settings_store, service, scheduler)
