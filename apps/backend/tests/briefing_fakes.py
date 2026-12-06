import uuid

from ved_backend.family import Family
from ved_backend.llm.base import AssistantMessage
from ved_backend.push import DeliveryReport, Notification


class RecordingPush:
    def __init__(self, devices=(), configured: bool = True, sent: int = 1) -> None:
        self.configured = configured
        self.devices = set(devices)
        self.sent: list[tuple[uuid.UUID, Notification]] = []
        self._sent_count = sent

    async def subscription_count(self, user_id: uuid.UUID) -> int:
        return 1 if user_id in self.devices else 0

    async def send(
        self, user_id: uuid.UUID, notification: Notification
    ) -> DeliveryReport:
        self.sent.append((user_id, notification))
        return DeliveryReport(sent=self._sent_count, expired=0)

    def bodies_for(self, user_id: uuid.UUID) -> list[str]:
        return [item.body for who, item in self.sent if who == user_id]


class FakeFamily:
    def __init__(self, people=()) -> None:
        self._family = Family.model_validate({"people": list(people)})

    async def current(self) -> Family:
        return self._family

    async def aclose(self) -> None:
        return None


class FakeRemote:
    def __init__(self, replies=None) -> None:
        self.replies = dict(replies or {})
        self.calls: list[tuple[str, str]] = []

    async def call(self, user_id, connection, tool, arguments=None):
        self.calls.append((connection, tool))
        reply = self.replies[(connection, tool)]
        if isinstance(reply, Exception):
            raise reply
        return reply


class FakeProvider:
    model = "fake-model"

    def __init__(self, text: str = "Good morning! Here is your day.") -> None:
        self.text = text
        self.requests: list[dict] = []
        self.error: Exception | None = None

    async def complete(self, *, system, messages, tools):
        self.requests.append(
            {"system": system, "messages": list(messages), "tools": list(tools)}
        )
        if self.error is not None:
            raise self.error
        return AssistantMessage(text=self.text)

    def stream(self, *, system, messages, tools):
        raise NotImplementedError
