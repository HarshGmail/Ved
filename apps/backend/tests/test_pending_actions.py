import asyncio
import os
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, update
from ved_db import (
    PENDING_ACTION_SUMMARY_MAX_LENGTH,
    Conversation,
    FamilyNote,
    PendingAction,
    PrivateNote,
    Reminder,
)

from ved_backend.pending_actions import (
    PendingActionAlreadyDecidedError,
    PendingActionExpiredError,
    PendingActionNotFoundError,
    PendingActionStore,
    approved_prompt,
    declined_prompt,
    recorded_decision,
    summarise_action,
)

pytestmark = pytest.mark.skipif(
    not os.environ.get("VED_TEST_DATABASE_URL"),
    reason="Set VED_TEST_DATABASE_URL to run database-backed tests",
)


@pytest.fixture
def store(session_factory):
    return PendingActionStore(session_factory)


async def conversation_for(session_factory, owner) -> uuid.UUID:
    async with session_factory() as session:
        conversation = Conversation(user_id=owner.id, title="t")
        session.add(conversation)
        await session.commit()
        return conversation.id


async def attached(store, session_factory, owner, tool="reminders.delete", **args):
    record = await store.request(owner.id, tool, args or {"reminder_id": "r1"})
    conversation_id = await conversation_for(session_factory, owner)
    await store.attach(owner.id, [record.id], conversation_id)
    return record, conversation_id


async def stored_row(session_factory, action_id) -> PendingAction:
    async with session_factory() as session:
        return await session.get(PendingAction, action_id)


def test_the_summary_names_the_action_the_tool_and_its_arguments():
    summary = summarise_action("plan.delete_reminder", {"reminderId": "abc"})

    assert summary == "Delete reminder (plan): reminderId: abc"


def test_a_described_detail_replaces_the_raw_arguments():
    summary = summarise_action("notes.forget", {"note_id": "x"}, "“Wifi is X”")

    assert summary == "Forget (notes): “Wifi is X”"


def test_the_summary_is_capped_and_collapses_whitespace():
    summary = summarise_action("a.delete", {"text": "word " * 400})

    assert len(summary) <= PENDING_ACTION_SUMMARY_MAX_LENGTH
    assert "\n" not in summary


async def test_a_request_is_recorded_pending_with_a_ten_minute_expiry(
    store, session_factory, user
):
    before = datetime.now(UTC)

    record = await store.request(user.id, "reminders.delete", {"reminder_id": "r1"})

    row = await stored_row(session_factory, record.id)
    assert row.status == "pending"
    assert row.user_id == user.id
    assert row.conversation_id is None
    assert row.arguments == {"reminder_id": "r1"}
    assert row.decided_at is None
    assert timedelta(minutes=9, seconds=59) < row.expires_at - before
    assert row.expires_at - before < timedelta(minutes=10, seconds=5)


async def test_a_note_is_described_by_its_text(store, session_factory, user):
    async with session_factory() as session:
        note = PrivateNote(user_id=user.id, text="Wifi password is hunter2")
        session.add(note)
        await session.commit()

    record = await store.request(user.id, "notes.forget", {"note_id": str(note.id)})

    assert "Wifi password is hunter2" in record.summary
    assert str(note.id) not in record.summary


async def test_a_family_note_is_described_only_for_its_author(
    store, session_factory, user, other_user
):
    async with session_factory() as session:
        note = FamilyNote(text="Trip on the 5th", author_user_id=user.id)
        session.add(note)
        await session.commit()

    mine = await store.request(user.id, "family.forget", {"note_id": str(note.id)})
    theirs = await store.request(
        other_user.id, "family.forget", {"note_id": str(note.id)}
    )

    assert "Trip on the 5th" in mine.summary
    assert "Trip on the 5th" not in theirs.summary


async def test_a_reminder_is_described_by_its_text(store, session_factory, user):
    async with session_factory() as session:
        reminder = Reminder(
            user_id=user.id, text="Call Amma", due_at=datetime.now(UTC)
        )
        session.add(reminder)
        await session.commit()

    record = await store.request(
        user.id, "reminders.delete", {"reminder_id": str(reminder.id)}
    )

    assert record.summary == "Delete (reminders): “Call Amma”"


async def test_a_malformed_id_falls_back_to_the_raw_arguments(store, user):
    record = await store.request(user.id, "notes.forget", {"note_id": "nope"})

    assert "note_id: nope" in record.summary


async def test_another_persons_note_is_never_described(
    store, session_factory, user, other_user
):
    async with session_factory() as session:
        note = PrivateNote(user_id=other_user.id, text="secret")
        session.add(note)
        await session.commit()

    record = await store.request(user.id, "notes.forget", {"note_id": str(note.id)})

    assert "secret" not in record.summary


async def test_attach_links_only_the_callers_unlinked_actions(
    store, session_factory, user, other_user
):
    mine = await store.request(user.id, "a.delete", {})
    theirs = await store.request(other_user.id, "a.delete", {})
    conversation_id = await conversation_for(session_factory, user)

    await store.attach(user.id, [mine.id, theirs.id], conversation_id)

    assert (await stored_row(session_factory, mine.id)).conversation_id == (
        conversation_id
    )
    assert (await stored_row(session_factory, theirs.id)).conversation_id is None


async def test_waiting_lists_only_this_conversations_pending_actions(
    store, session_factory, user
):
    first, conversation_id = await attached(store, session_factory, user)
    second = await store.request(user.id, "a.delete", {})
    await store.attach(user.id, [second.id], conversation_id)
    elsewhere, _ = await attached(store, session_factory, user)
    await store.decide(user.id, first.id, approve=False)

    waiting = await store.waiting_in(user.id, conversation_id)

    assert [action.id for action in waiting] == [second.id]
    assert elsewhere.id not in [action.id for action in waiting]


async def test_waiting_never_shows_another_users_actions(
    store, session_factory, user, other_user
):
    _, conversation_id = await attached(store, session_factory, user)

    assert await store.waiting_in(other_user.id, conversation_id) == []


async def test_approving_marks_it_decided_once(store, session_factory, user):
    record, _ = await attached(store, session_factory, user)

    decided = await store.decide(user.id, record.id, approve=True)

    assert decided.status == "approved"
    assert decided.decided_at is not None
    with pytest.raises(PendingActionAlreadyDecidedError) as error:
        await store.decide(user.id, record.id, approve=True)
    assert error.value.status == "approved"


async def test_a_denied_action_cannot_then_be_approved(store, session_factory, user):
    record, _ = await attached(store, session_factory, user)
    await store.decide(user.id, record.id, approve=False)

    with pytest.raises(PendingActionAlreadyDecidedError):
        await store.decide(user.id, record.id, approve=True)

    assert (await stored_row(session_factory, record.id)).status == "denied"


async def test_two_simultaneous_approvals_claim_it_once(store, session_factory, user):
    record, _ = await attached(store, session_factory, user)

    outcomes = await asyncio.gather(
        *(store.decide(user.id, record.id, approve=True) for _ in range(5)),
        return_exceptions=True,
    )

    winners = [o for o in outcomes if not isinstance(o, Exception)]
    assert len(winners) == 1
    assert all(
        isinstance(o, PendingActionAlreadyDecidedError)
        for o in outcomes
        if isinstance(o, Exception)
    )


async def test_someone_elses_action_is_not_found(
    store, session_factory, user, other_user
):
    record, _ = await attached(store, session_factory, user)

    with pytest.raises(PendingActionNotFoundError):
        await store.decide(other_user.id, record.id, approve=True)
    with pytest.raises(PendingActionNotFoundError):
        await store.check_decidable(other_user.id, record.id)
    with pytest.raises(PendingActionNotFoundError):
        await store.get(other_user.id, record.id)

    assert (await stored_row(session_factory, record.id)).status == "pending"


async def test_an_unknown_action_is_not_found(store, user):
    with pytest.raises(PendingActionNotFoundError):
        await store.decide(user.id, uuid.uuid4(), approve=True)


async def test_an_action_with_no_conversation_cannot_be_decided(store, user):
    record = await store.request(user.id, "a.delete", {})

    with pytest.raises(PendingActionNotFoundError):
        await store.check_decidable(user.id, record.id)
    with pytest.raises(PendingActionNotFoundError):
        await store.decide(user.id, record.id, approve=True)


async def test_an_expired_action_cannot_be_approved(session_factory, user):
    store = PendingActionStore(session_factory, lifetime=timedelta(seconds=-1))
    record, _ = await attached(store, session_factory, user)

    with pytest.raises(PendingActionExpiredError):
        await store.decide(user.id, record.id, approve=True)

    assert (await stored_row(session_factory, record.id)).status == "expired"


async def test_an_expired_action_is_no_longer_listed(session_factory, user):
    store = PendingActionStore(session_factory, lifetime=timedelta(seconds=-1))
    record, conversation_id = await attached(store, session_factory, user)

    assert await store.waiting_in(user.id, conversation_id) == []
    assert (await stored_row(session_factory, record.id)).status == "expired"


async def test_an_action_expires_when_its_time_passes(store, session_factory, user):
    record, _ = await attached(store, session_factory, user)
    async with session_factory() as session:
        await session.execute(
            update(PendingAction)
            .where(PendingAction.id == record.id)
            .values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
        )
        await session.commit()

    with pytest.raises(PendingActionExpiredError):
        await store.check_decidable(user.id, record.id)


async def test_a_decided_action_is_not_swept_to_expired(
    session_factory, user
):
    store = PendingActionStore(session_factory)
    record, _ = await attached(store, session_factory, user)
    await store.decide(user.id, record.id, approve=True)
    async with session_factory() as session:
        await session.execute(
            update(PendingAction)
            .where(PendingAction.id == record.id)
            .values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
        )
        await session.commit()

    with pytest.raises(PendingActionAlreadyDecidedError):
        await store.check_decidable(user.id, record.id)


async def test_the_result_is_stored_on_an_approved_action(
    store, session_factory, user
):
    record, _ = await attached(store, session_factory, user)
    await store.decide(user.id, record.id, approve=True)

    await store.record_result(user.id, record.id, '{"ok":true}', failed=False)

    row = await stored_row(session_factory, record.id)
    assert row.result == '{"ok":true}'
    assert row.result_failed is False


async def test_a_result_is_never_stored_on_an_undecided_action(
    store, session_factory, user
):
    record, _ = await attached(store, session_factory, user)

    await store.record_result(user.id, record.id, "sneaky", failed=False)

    assert (await stored_row(session_factory, record.id)).result is None


async def test_deleting_the_conversation_removes_its_pending_actions(
    store, session_factory, user
):
    record, conversation_id = await attached(store, session_factory, user)
    async with session_factory() as session:
        await session.delete(await session.get(Conversation, conversation_id))
        await session.commit()

    async with session_factory() as session:
        remaining = await session.scalars(select(PendingAction))
        assert record.id not in [row.id for row in remaining]


async def test_the_decision_prompts_carry_the_summary_and_a_bounded_outcome(
    store, user
):
    record = await store.request(user.id, "reminders.delete", {"reminder_id": "r1"})

    approved = approved_prompt(record, "x" * 5000, failed=False)
    failed = approved_prompt(record, "boom", failed=True)
    declined = declined_prompt(record)

    assert record.summary in approved
    assert len(approved) < 2000
    assert "succeeded" in approved
    assert "failed" in failed
    assert "Deny" in declined and record.summary in declined
    assert recorded_decision(record, True) == f"Approved: {record.summary}"
    assert recorded_decision(record, False) == f"Declined: {record.summary}"
