from fastapi import APIRouter, Request

from ved_backend.briefing.schemas import (
    BriefingSendResult,
    BriefingSettingsResponse,
    BriefingSettingsUpdate,
)
from ved_backend.briefing.settings_store import BriefingPreferences
from ved_backend.briefing.wiring import Briefing
from ved_backend.config import settings
from ved_backend.users import CurrentUser

TIME_FORMAT = "%H:%M"

router = APIRouter(prefix="/briefing")


def briefing_of(request: Request) -> Briefing:
    return request.app.state.briefing


def settings_response(preferences: BriefingPreferences) -> BriefingSettingsResponse:
    return BriefingSettingsResponse(
        enabled=preferences.enabled,
        send_at=preferences.send_at.strftime(TIME_FORMAT),
        birthday_alerts=preferences.birthday_alerts,
        timezone=settings.timezone,
    )


@router.get("/settings")
async def read_briefing_settings(
    user: CurrentUser, request: Request
) -> BriefingSettingsResponse:
    preferences = await briefing_of(request).settings_store.get(user.id)
    return settings_response(preferences)


@router.put("/settings")
async def update_briefing_settings(
    update: BriefingSettingsUpdate, user: CurrentUser, request: Request
) -> BriefingSettingsResponse:
    preferences = await briefing_of(request).settings_store.update(
        user.id,
        enabled=update.enabled,
        send_at=update.send_at_time,
        birthday_alerts=update.birthday_alerts,
    )
    return settings_response(preferences)


@router.post("/send")
async def send_briefing_now(user: CurrentUser, request: Request) -> BriefingSendResult:
    result = await briefing_of(request).service.deliver(user.id)
    return BriefingSendResult(
        conversation_id=result.conversation_id, devices_reached=result.devices_reached
    )
