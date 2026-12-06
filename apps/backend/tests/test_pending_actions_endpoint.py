import asyncio
import json
import os
import uuid
from datetime import UTC, datetime, timedelta

import httpx2
import pytest
from sqlalchemy import select, update
from ved_db import ConversationMessage, PendingAction, User

from test_agent import FakeToolbox, ScriptedProvider
from ved_backend.agent import Agent
from ved_backend.llm.base import AssistantMessage, ToolCall, ToolSpec
from ved_backend.main import app
from ved_backend.memory import ConversationStore
from ved_backend.pending_actions import PendingActionStore
from ved_backend.turns import TurnRegistry
from ved_backend.users import current_user

pytestmark = pytest.mark.skipif(
    not os.environ.get("VED_TEST_DATABASE_URL"),
    reason="Set VED_TEST_DATABASE_URL to run database-backed tests",
)

DELETE = ToolSpec(
    name="reminders.delete",
    description="",
    input_schema={},
    needs_confirmation=True,
)
RECORDED_ARGUMENTS = {"reminder_id": "r1"}


def delete_round() -> AssistantMessage:
    return AssistantMessage(
        tool_calls=[
            ToolCall(id="d1", name="reminders.delete", arguments=RECORDED_ARGUMENTS)
        ]
    )


def parse_events(body: str) -> list[tuple[str, dict]]:
    events = []
    for block in body.strip().split("\n\n"):
        name = ""
        data = ""
        for line in block.splitlines():
            if line.startswith("event:"):
                name = line.removeprefix("event:").strip()
            elif line.startswith("data:"):
                data += line.removeprefix("data:").strip()
        if name:
            events.append((name, json.loads(data) if data else {}))
    return events


def names_of(events) -> list[str]:
    return [name for name, _ in events]


class Wiring:
    def __init__(self, session_factory, replies):
        self.toolbox = FakeToolbox(
            {"reminders.delete": ('{"deleted":"r1"}', False)}, tools=[DELETE]
        )
        self.provider = ScriptedProvider(replies)
        self.pending = PendingActionStore(session_factory)
        self.session_factory = session_factory
        self.agent = Agent(
            self.provider,
            self.toolbox,
            max_tool_rounds=4,
            timezone="Asia/Kolkata",
            pending_actions=self.pending,
        )
        app.state.agent = self.agent
        app.state.toolbox = self.toolbox
        app.state.conversations = ConversationStore(session_factory, history_limit=20)
        app.state.pending_actions = self.pending
        app.state.indexer = None
        app.state.turns = TurnRegistry()

    def client(self, person: User) -> httpx2.AsyncClient:
        app.dependency_overrides[current_user] = lambda: person
        return httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app), base_url="http://ved.test"
        )


@pytest.fixture
def wire(session_factory, user, other_user):
    def _wire(*replies: AssistantMessage) -> Wiring:
        return Wiring(session_factory, list(replies))

    yield _wire
    app.dependency_overrides.pop(current_user, None)
    for name in ("agent", "toolbox", "conversations", "pending_actions", "turns"):
        setattr(app.state, name, None)


async def ask_to_delete(wiring: Wiring, person: User):
    client = wiring.client(person)
    response = await client.post(
        "/agent/message/stream", json={"prompt": "delete my reminder"}
    )
    events = parse_events(response.text)
    done = dict(events)["done"]
    return client, events, done


def waiting_reply(*extra: AssistantMessage) -> list[AssistantMessage]:
    return [delete_round(), AssistantMessage(text="Waiting for you."), *extra]


async def test_a_confirming_tool_pauses_the_turn_and_emits_a_confirm_event(
    wire, user
):
    wiring = wire(*waiting_reply())

    _, events, done = await ask_to_delete(wiring, user)

    assert wiring.toolbox.calls == []
    assert "confirm" in names_of(events)
    assert "tool" not in names_of(events)
    confirm = dict(events)["confirm"]["action"]
    assert confirm["status"] == "pending"
    assert confirm["tool_name"] == "reminders.delete"
    assert confirm["summary"].startswith("Delete (reminders)")
    assert done["pending_actions"] == [confirm]
    assert done["text"] == "Waiting for you."


async def test_the_pending_action_is_stored_and_listed_for_the_conversation(
    wire, session_factory, user
):
    wiring = wire(*waiting_reply())

    client, _, done = await ask_to_delete(wiring, user)

    listing = await client.get(
        f"/conversations/{done['conversation_id']}/pending-actions"
    )
    assert listing.status_code == 200
    assert listing.json()["actions"] == done["pending_actions"]
    async with session_factory() as session:
        row = await session.scalar(select(PendingAction))
    assert row.arguments == RECORDED_ARGUMENTS
    assert str(row.conversation_id) == done["conversation_id"]
    assert row.status == "pending"


async def test_pending_actions_of_a_conversation_are_private(
    wire, user, other_user
):
    wiring = wire(*waiting_reply())
    _, _, done = await ask_to_delete(wiring, user)

    response = await wiring.client(other_user).get(
        f"/conversations/{done['conversation_id']}/pending-actions"
    )

    assert response.status_code == 404


async def test_approving_executes_the_recorded_call_exactly_once_and_continues(
    wire, session_factory, user
):
    wiring = wire(*waiting_reply(AssistantMessage(text="It is deleted.")))
    client, _, done = await ask_to_delete(wiring, user)
    action_id = done["pending_actions"][0]["id"]

    response = await client.post(f"/pending-actions/{action_id}/approve")

    events = parse_events(response.text)
    assert response.status_code == 200
    assert wiring.toolbox.calls == [("reminders.delete", RECORDED_ARGUMENTS)]
    assert wiring.toolbox.user_ids == [user.id]
    assert dict(events)["decided"] == {
        "action_id": action_id,
        "status": "approved",
        "failed": False,
    }
    assert names_of(events).index("decided") < names_of(events).index("done")
    assert dict(events)["done"]["text"] == "It is deleted."
    async with session_factory() as session:
        row = await session.scalar(select(PendingAction))
        texts = list(
            await session.scalars(
                select(ConversationMessage.text).order_by(ConversationMessage.sequence)
            )
        )
    assert row.status == "approved"
    assert row.decided_at is not None
    assert row.result == '{"deleted":"r1"}'
    assert row.result_failed is False
    assert texts[-2].startswith("Approved: Delete (reminders)")
    assert texts[-1] == "It is deleted."


async def test_the_model_is_told_the_outcome_when_the_person_approves(
    wire, user
):
    wiring = wire(*waiting_reply(AssistantMessage(text="It is deleted.")))
    client, _, done = await ask_to_delete(wiring, user)

    await client.post(f"/pending-actions/{done['pending_actions'][0]['id']}/approve")

    last_prompt = wiring.provider.seen[-1][-1].text
    assert "tapped Approve" in last_prompt
    assert '{"deleted":"r1"}' in last_prompt


async def test_approving_twice_does_not_run_it_again(wire, user):
    wiring = wire(*waiting_reply(AssistantMessage(text="Done.")))
    client, _, done = await ask_to_delete(wiring, user)
    action_id = done["pending_actions"][0]["id"]

    first = await client.post(f"/pending-actions/{action_id}/approve")
    second = await client.post(f"/pending-actions/{action_id}/approve")

    assert first.status_code == 200
    assert second.status_code == 409
    assert wiring.toolbox.calls == [("reminders.delete", RECORDED_ARGUMENTS)]


async def test_simultaneous_approvals_run_it_exactly_once(wire, user):
    wiring = wire(*waiting_reply(AssistantMessage(text="Done.")))
    client, _, done = await ask_to_delete(wiring, user)
    action_id = done["pending_actions"][0]["id"]

    responses = await asyncio.gather(
        *(client.post(f"/pending-actions/{action_id}/approve") for _ in range(4))
    )

    assert len(wiring.toolbox.calls) == 1
    assert sorted(response.status_code for response in responses).count(200) >= 1


async def test_a_request_body_cannot_change_what_runs(wire, user):
    wiring = wire(*waiting_reply(AssistantMessage(text="Done.")))
    client, _, done = await ask_to_delete(wiring, user)
    action_id = done["pending_actions"][0]["id"]

    await client.post(
        f"/pending-actions/{action_id}/approve",
        json={"arguments": {"reminder_id": "everything"}, "tool_name": "x.y"},
    )

    assert wiring.toolbox.calls == [("reminders.delete", RECORDED_ARGUMENTS)]


async def test_denying_runs_nothing_and_tells_the_model(wire, session_factory, user):
    wiring = wire(*waiting_reply(AssistantMessage(text="Okay, I left it.")))
    client, _, done = await ask_to_delete(wiring, user)
    action_id = done["pending_actions"][0]["id"]

    response = await client.post(f"/pending-actions/{action_id}/deny")

    events = parse_events(response.text)
    assert wiring.toolbox.calls == []
    assert dict(events)["decided"] == {
        "action_id": action_id,
        "status": "denied",
        "failed": False,
    }
    assert dict(events)["done"]["text"] == "Okay, I left it."
    assert "tapped Deny" in wiring.provider.seen[-1][-1].text
    async with session_factory() as session:
        row = await session.scalar(select(PendingAction))
    assert row.status == "denied"
    assert row.result is None


async def test_a_denied_action_cannot_be_approved_afterwards(wire, user):
    wiring = wire(*waiting_reply(AssistantMessage(text="Okay.")))
    client, _, done = await ask_to_delete(wiring, user)
    action_id = done["pending_actions"][0]["id"]
    await client.post(f"/pending-actions/{action_id}/deny")

    response = await client.post(f"/pending-actions/{action_id}/approve")

    assert response.status_code == 409
    assert wiring.toolbox.calls == []


async def test_another_user_cannot_decide_it(wire, session_factory, user, other_user):
    wiring = wire(*waiting_reply())
    _, _, done = await ask_to_delete(wiring, user)
    action_id = done["pending_actions"][0]["id"]
    intruder = wiring.client(other_user)

    approve = await intruder.post(f"/pending-actions/{action_id}/approve")
    deny = await intruder.post(f"/pending-actions/{action_id}/deny")

    assert approve.status_code == 404
    assert deny.status_code == 404
    assert wiring.toolbox.calls == []
    async with session_factory() as session:
        row = await session.scalar(select(PendingAction))
    assert row.status == "pending"


async def test_an_unknown_action_is_a_404(wire, user):
    wiring = wire()

    response = await wiring.client(user).post(
        f"/pending-actions/{uuid.uuid4()}/approve"
    )

    assert response.status_code == 404


async def test_an_expired_action_is_gone_and_does_not_run(
    wire, session_factory, user
):
    wiring = wire(*waiting_reply())
    client, _, done = await ask_to_delete(wiring, user)
    action_id = done["pending_actions"][0]["id"]
    async with session_factory() as session:
        await session.execute(
            update(PendingAction).values(
                expires_at=datetime.now(UTC) - timedelta(seconds=1)
            )
        )
        await session.commit()

    response = await client.post(f"/pending-actions/{action_id}/approve")
    listing = await client.get(
        f"/conversations/{done['conversation_id']}/pending-actions"
    )

    assert response.status_code == 410
    assert wiring.toolbox.calls == []
    assert listing.json() == {"actions": []}
    async with session_factory() as session:
        row = await session.scalar(select(PendingAction))
    assert row.status == "expired"


async def test_a_failed_tool_after_approval_is_reported_and_stored(
    wire, session_factory, user
):
    wiring = wire(*waiting_reply(AssistantMessage(text="That failed.")))
    wiring.toolbox._results["reminders.delete"] = ("No reminder r1", True)
    client, _, done = await ask_to_delete(wiring, user)
    action_id = done["pending_actions"][0]["id"]

    response = await client.post(f"/pending-actions/{action_id}/approve")

    events = parse_events(response.text)
    assert dict(events)["decided"]["failed"] is True
    assert "failed" in wiring.provider.seen[-1][-1].text
    async with session_factory() as session:
        row = await session.scalar(select(PendingAction))
    assert row.result_failed is True


async def test_the_model_cannot_decide_anything_through_a_tool_call(wire, user):
    wiring = wire(
        delete_round(),
        AssistantMessage(
            tool_calls=[
                ToolCall(id="x", name="pending-actions.approve", arguments={})
            ]
        ),
        AssistantMessage(text="Waiting."),
    )

    _, _, done = await ask_to_delete(wiring, user)

    assert ("reminders.delete", RECORDED_ARGUMENTS) not in wiring.toolbox.calls
    assert done["pending_actions"][0]["status"] == "pending"


async def test_losing_the_race_after_the_check_is_reported_as_a_stream_error(
    wire, session_factory, user
):
    from ved_backend.main import stream_decision
    from ved_backend.users import speaker_for

    wiring = wire(*waiting_reply(AssistantMessage(text="Done.")))
    client, _, done = await ask_to_delete(wiring, user)
    action_id = uuid.UUID(done["pending_actions"][0]["id"])
    record = await wiring.pending.check_decidable(user.id, action_id)
    await wiring.pending.decide(user.id, action_id, approve=True)

    items = [
        item
        async for item in stream_decision(
            user.id, speaker_for(user, None), record, approve=True
        )
    ]

    assert [type(item).__name__ for item in items] == ["StreamErrorEvent"]
    assert "already approved" in items[0].detail
    assert wiring.toolbox.calls == []
