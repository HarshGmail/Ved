import uuid
from datetime import time

from pydantic import BaseModel, Field

TIME_OF_DAY_PATTERN = r"^([01]\d|2[0-3]):[0-5]\d(:[0-5]\d)?$"


class BriefingSettingsResponse(BaseModel):
    enabled: bool
    send_at: str
    birthday_alerts: bool
    timezone: str


class BriefingSettingsUpdate(BaseModel):
    enabled: bool | None = None
    send_at: str | None = Field(default=None, pattern=TIME_OF_DAY_PATTERN)
    birthday_alerts: bool | None = None

    @property
    def send_at_time(self) -> time | None:
        if self.send_at is None:
            return None
        return time.fromisoformat(self.send_at).replace(second=0)


class BriefingSendResult(BaseModel):
    conversation_id: uuid.UUID
    devices_reached: int
