import json
import time
import uuid
from datetime import UTC, datetime

import anyio
import anyio.lowlevel
import pytest
from ved_db import User

from ved_backend import agent as agent_module
from ved_backend.acknowledgements import DEFAULT_ACKNOWLEDGEMENT, acknowledgement_for
from ved_backend.agent import (
    CONFIRMATION_UNAVAILABLE_RESULT,
    SPOKEN_CONFIRMATION_RESULT,
    SPOKEN_REPLY_LINE,
    SYSTEM_PROMPT,
    TOOL_LIMIT_MESSAGE,
    Agent,
)
from ved_backend.family import Family, family_block
from ved_backend.llm.base import (
    AssistantMessage,
    LLMRequestError,
    Message,
    ReasoningDelta,
    TextDelta,
    ToolCall,
    ToolSpec,
    UserMessage,
)
from ved_backend.llm.stub import StubProvider
from ved_backend.pending_actions import PendingActionRecord
from ved_backend.schemas import (
    AcknowledgementEvent,
    AgentTurn,
    ConfirmationRequiredEvent,
    ThinkingEvent,
    TokenEvent,
    ToolFinishedEvent,
    ToolStartedEvent,
)
from ved_backend.tools.toolbox import ToolNotAvailableError
from ved_backend.users import speaker_label

USER_ID = uuid.uuid4()
USER_LINE = "You are talking with Harsh."
CREATE = ToolSpec(name="reminders.create", description="", input_schema={})
LIST = ToolSpec(name="reminders.list", description="", input_schema={})
SEARCH = ToolSpec(name="memory.search", description="", input_schema={})


class FakeToolbox:
    def __init__(self, results=None, tools=(CREATE,)):
        self.tools = list(tools)
        self.calls: list[tuple[str, dict]] = []
        self.user_ids: list[uuid.UUID] = []
        self._results = results or {}

    async def tools_for(self, user_id):
        return list(self.tools)

    async def call(self, name, arguments, *, user_id):
        self.calls.append((name, arguments))
        self.user_ids.append(user_id)
        if name not in {tool.name for tool in self.tools}:
            raise ToolNotAvailableError(name)
        return self._results.get(name, ('{"id":"r1"}', False))


class ScriptedProvider:
    model = "scripted"

    def __init__(self, replies: list[AssistantMessage]):
        self._replies = list(replies)
        self.seen: list[list[Message]] = []
        self.systems: list[str] = []
        self.toolsets: list[list[ToolSpec]] = []

    async def complete(self, *, system, messages, tools):
        self.seen.append(list(messages))
        self.systems.append(system)
        self.toolsets.append(list(tools))
        return self._replies.pop(0)

    async def stream(self, *, system, messages, tools):
        await anyio.lowlevel.checkpoint()
        reply = await self.complete(system=system, messages=messages, tools=tools)
        for word in reply.text.split(" "):
            yield TextDelta(text=word + " ")
        yield reply


class FailingMidStreamProvider:
    model = "failing"

    async def stream(self, *, system, messages, tools):
        yield TextDelta(text="Partial ")
        raise LLMRequestError("connection dropped")


def create_call(**arguments):
    return AssistantMessage(
        tool_calls=[ToolCall(id="c1", name="reminders.create", arguments=arguments)]
    )


@pytest.fixture
def toolbox():
    return FakeToolbox()


async def test_plain_reply_skips_the_toolbox(toolbox):
    agent = Agent(
        ScriptedProvider([AssistantMessage(text="hello")]),
        toolbox,
        max_tool_rounds=4,
        timezone="Asia/Kolkata",
    )

    reply = await agent.run("hi", (), user_id=USER_ID, user_line=USER_LINE)

    assert reply.text == "hello"
    assert reply.tool_calls == []
    assert toolbox.calls == []


async def test_tool_call_is_executed_then_summarised(toolbox):
    provider = ScriptedProvider(
        [create_call(text="call Mom"), AssistantMessage(text="Reminder set.")]
    )
    agent = Agent(provider, toolbox, max_tool_rounds=4, timezone="Asia/Kolkata")

    reply = await agent.run(
        "remind me to call Mom", (), user_id=USER_ID, user_line=USER_LINE
    )

    assert reply.text == "Reminder set."
    assert toolbox.calls == [("reminders.create", {"text": "call Mom"})]
    assert toolbox.user_ids == [USER_ID]
    assert reply.tool_calls[0].name == "reminders.create"
    assert reply.tool_calls[0].failed is False


async def test_the_model_sees_the_tool_result(toolbox):
    provider = ScriptedProvider(
        [create_call(text="call Mom"), AssistantMessage(text="done")]
    )
    agent = Agent(provider, toolbox, max_tool_rounds=4, timezone="Asia/Kolkata")

    await agent.run("remind me to call Mom", (), user_id=USER_ID, user_line=USER_LINE)

    final_turn = provider.seen[-1]
    assert final_turn[-1].outcomes[0].content == '{"id":"r1"}'


async def test_tool_errors_are_returned_to_the_model_not_raised():
    toolbox = FakeToolbox(
        results={"reminders.create": ("due_at must include a UTC offset", True)}
    )
    provider = ScriptedProvider(
        [create_call(due_at="8pm"), AssistantMessage(text="Let me fix that.")]
    )
    agent = Agent(provider, toolbox, max_tool_rounds=4, timezone="Asia/Kolkata")

    reply = await agent.run(
        "remind me at 8pm", (), user_id=USER_ID, user_line=USER_LINE
    )

    assert reply.tool_calls[0].failed is True
    assert provider.seen[-1][-1].outcomes[0].is_error is True


async def test_unknown_tools_do_not_crash_the_turn():
    toolbox = FakeToolbox(tools=[])
    provider = ScriptedProvider([create_call(), AssistantMessage(text="sorry")])
    agent = Agent(provider, toolbox, max_tool_rounds=4, timezone="Asia/Kolkata")

    reply = await agent.run("remind me", (), user_id=USER_ID, user_line=USER_LINE)

    assert reply.text == "sorry"
    assert reply.tool_calls[0].failed is True


async def test_a_looping_model_is_cut_off(toolbox):
    provider = ScriptedProvider([create_call(text="again") for _ in range(4)])
    agent = Agent(provider, toolbox, max_tool_rounds=4, timezone="Asia/Kolkata")

    reply = await agent.run("remind me", (), user_id=USER_ID, user_line=USER_LINE)

    assert reply.text == TOOL_LIMIT_MESSAGE
    assert len(toolbox.calls) == 4


class FixedClock:
    def __init__(self, moment: datetime) -> None:
        self._moment = moment

    def now(self, zone):
        return self._moment.astimezone(zone)


async def test_system_prompt_is_identical_across_turns_at_different_times(
    toolbox, monkeypatch
):
    provider = ScriptedProvider(
        [AssistantMessage(text="first"), AssistantMessage(text="second")]
    )
    agent = Agent(provider, toolbox, max_tool_rounds=4, timezone="Asia/Kolkata")

    monkeypatch.setattr(
        agent_module, "datetime", FixedClock(datetime(2026, 1, 1, 8, 0, tzinfo=UTC))
    )
    await agent.run("hello", (), user_id=USER_ID, user_line=USER_LINE)
    monkeypatch.setattr(
        agent_module, "datetime", FixedClock(datetime(2026, 6, 1, 20, 30, tzinfo=UTC))
    )
    await agent.run("hello again", (), user_id=USER_ID, user_line=USER_LINE)

    assert provider.systems == [SYSTEM_PROMPT, SYSTEM_PROMPT]


async def test_system_prompt_and_tools_are_byte_identical_across_turns(
    toolbox, monkeypatch
):
    provider = ScriptedProvider(
        [AssistantMessage(text="first"), AssistantMessage(text="second")]
    )
    agent = Agent(provider, toolbox, max_tool_rounds=4, timezone="Asia/Kolkata")

    await agent.run("hello", (), user_id=USER_ID, user_line=USER_LINE)
    await agent.run("who am I", (), user_id=USER_ID, user_line=USER_LINE)

    first, second = (
        json.dumps([tool.model_dump() for tool in toolset])
        for toolset in provider.toolsets
    )
    assert first == second
    assert provider.systems[0] == provider.systems[1]


async def test_the_user_line_names_the_signed_in_user(toolbox, monkeypatch):
    provider = ScriptedProvider([AssistantMessage(text="hi")])
    agent = Agent(provider, toolbox, max_tool_rounds=4, timezone="Asia/Kolkata")

    await agent.run(
        "who am I",
        (),
        user_id=USER_ID,
        user_line="You are talking with Asha.",
    )

    assert "You are talking with Asha." in provider.seen[0][-1].text


async def test_latest_user_message_starts_with_the_current_time(toolbox, monkeypatch):
    monkeypatch.setattr(
        agent_module, "datetime", FixedClock(datetime(2026, 1, 1, 8, 0, tzinfo=UTC))
    )
    provider = ScriptedProvider([AssistantMessage(text="hi")])
    agent = Agent(provider, toolbox, max_tool_rounds=4, timezone="Asia/Kolkata")

    await agent.run("remind me at 8 PM", (), user_id=USER_ID, user_line=USER_LINE)

    last_message = provider.seen[0][-1]
    assert last_message.text == (
        "Current time: Thursday 01 January 2026, 13:30 +0530, timezone Asia/Kolkata.\n"
        "You are talking with Harsh.\n"
        "No apps are connected; the user can add them on the Connections page.\n\n"
        "remind me at 8 PM"
    )


async def test_history_and_the_saved_turn_never_carry_the_time_line(toolbox):
    history = [UserMessage(text="earlier question"), AssistantMessage(text="earlier")]
    provider = ScriptedProvider([AssistantMessage(text="reply")])
    agent = Agent(provider, toolbox, max_tool_rounds=4, timezone="Asia/Kolkata")

    reply = await agent.run("now", history, user_id=USER_ID, user_line=USER_LINE)

    assert provider.seen[0][:2] == history
    assert "Current time:" not in reply.text
    assert len(history) == 2
    assert all("Current time:" not in message.text for message in history)


async def collect(agent, prompt):
    return [
        event
        async for event in agent.stream(
            prompt, (), user_id=USER_ID, user_line=USER_LINE
        )
    ]


async def test_stream_yields_tokens_in_order_then_the_turn(toolbox):
    provider = ScriptedProvider([AssistantMessage(text="Good morning to you")])
    agent = Agent(provider, toolbox, max_tool_rounds=4, timezone="Asia/Kolkata")

    events = await collect(agent, "hi")

    *tokens, final = events
    assert all(isinstance(token, TokenEvent) for token in tokens)
    assert "".join(token.text for token in tokens).strip() == "Good morning to you"
    assert final == AgentTurn(text="Good morning to you", model="scripted")


async def test_stream_announces_each_tool_around_its_execution(toolbox):
    provider = ScriptedProvider(
        [create_call(text="call Mom"), AssistantMessage(text="Reminder set.")]
    )
    agent = Agent(provider, toolbox, max_tool_rounds=4, timezone="Asia/Kolkata")

    events = await collect(agent, "remind me to call Mom")

    kinds = [type(event) for event in events]
    started = kinds.index(ToolStartedEvent)
    assert kinds[started + 1] is ToolFinishedEvent
    assert all(kind is TokenEvent for kind in kinds[started + 2 : -1])
    assert events[started] == ToolStartedEvent(
        name="reminders.create", arguments={"text": "call Mom"}
    )
    assert events[-1].tool_calls[0].name == "reminders.create"


async def test_stream_reports_a_failed_tool_and_feeds_the_error_back():
    toolbox = FakeToolbox(
        results={"reminders.create": ("due_at must include a UTC offset", True)}
    )
    provider = ScriptedProvider(
        [create_call(due_at="8pm"), AssistantMessage(text="Let me fix that.")]
    )
    agent = Agent(provider, toolbox, max_tool_rounds=4, timezone="Asia/Kolkata")

    events = await collect(agent, "remind me at 8pm")

    finished = next(e for e in events if isinstance(e, ToolFinishedEvent))
    assert finished.failed is True
    assert provider.seen[-1][-1].outcomes[0].is_error is True


async def test_stream_stops_a_looping_model(toolbox):
    provider = ScriptedProvider([create_call(text="again") for _ in range(3)])
    agent = Agent(provider, toolbox, max_tool_rounds=3, timezone="Asia/Kolkata")

    events = await collect(agent, "remind me")

    assert events[-1].text == TOOL_LIMIT_MESSAGE
    assert sum(isinstance(e, ToolStartedEvent) for e in events) == 3


async def test_stream_raises_when_the_model_fails_mid_reply(toolbox):
    agent = Agent(
        FailingMidStreamProvider(),
        toolbox,
        max_tool_rounds=4,
        timezone="Asia/Kolkata",
    )
    received = []

    with pytest.raises(LLMRequestError, match="connection dropped"):
        async for event in agent.stream("hi", (), user_id=USER_ID, user_line=USER_LINE):
            received.append(event)

    assert received == [TokenEvent(text="Partial ")]


async def test_stream_sends_the_same_system_prompt_every_round(toolbox):
    provider = ScriptedProvider(
        [create_call(text="call Mom"), AssistantMessage(text="done")]
    )
    agent = Agent(provider, toolbox, max_tool_rounds=4, timezone="Asia/Kolkata")

    await collect(agent, "remind me")

    assert provider.systems == [SYSTEM_PROMPT, SYSTEM_PROMPT]


class SlowToolbox(FakeToolbox):
    def __init__(self):
        super().__init__()
        self.started = anyio.Event()
        self.release = anyio.Event()
        self.finished = False

    async def call(self, name, arguments, *, user_id):
        self.started.set()
        await self.release.wait()
        self.finished = True
        return await super().call(name, arguments)


async def test_a_cancelled_stream_lets_a_running_tool_finish():
    toolbox = SlowToolbox()
    provider = ScriptedProvider(
        [create_call(text="call Mom"), AssistantMessage(text="done")]
    )
    agent = Agent(provider, toolbox, max_tool_rounds=4, timezone="Asia/Kolkata")
    received = []

    async def consume():
        async for event in agent.stream(
            "remind me", (), user_id=USER_ID, user_line=USER_LINE
        ):
            received.append(event)

    async with anyio.create_task_group() as group:
        group.start_soon(consume)
        await toolbox.started.wait()
        group.cancel_scope.cancel()
        toolbox.release.set()

    assert toolbox.finished is True
    assert not any(isinstance(event, AgentTurn) for event in received)


class ReasoningProvider(ScriptedProvider):
    def __init__(self, replies, reasoning_chunks=3):
        super().__init__(replies)
        self._reasoning_chunks = reasoning_chunks

    async def stream(self, *, system, messages, tools):
        for _ in range(self._reasoning_chunks):
            yield ReasoningDelta()
        async for chunk in super().stream(
            system=system, messages=messages, tools=tools
        ):
            yield chunk


async def test_thinking_is_announced_once_before_the_first_token(toolbox):
    provider = ReasoningProvider([AssistantMessage(text="Good morning")])
    agent = Agent(provider, toolbox, max_tool_rounds=4, timezone="Asia/Kolkata")

    events = await collect(agent, "hi")

    assert isinstance(events[0], ThinkingEvent)
    assert sum(isinstance(event, ThinkingEvent) for event in events) == 1
    assert isinstance(events[1], TokenEvent)
    assert events[-1].text == "Good morning"


async def test_thinking_is_announced_again_in_each_round_that_reasons(toolbox):
    provider = ReasoningProvider(
        [create_call(text="call Mom"), AssistantMessage(text="Reminder set.")]
    )
    agent = Agent(provider, toolbox, max_tool_rounds=4, timezone="Asia/Kolkata")

    events = await collect(agent, "remind me to call Mom")

    kinds = [type(event) for event in events]
    assert kinds.count(ThinkingEvent) == 2
    assert kinds.index(ThinkingEvent, 1) > kinds.index(ToolFinishedEvent)


async def test_run_ignores_thinking_and_returns_only_the_answer(toolbox):
    provider = ReasoningProvider([AssistantMessage(text="hello")])
    agent = Agent(provider, toolbox, max_tool_rounds=4, timezone="Asia/Kolkata")

    reply = await agent.run("hi", (), user_id=USER_ID, user_line=USER_LINE)

    assert reply.text == "hello"


async def test_a_tool_call_first_round_is_acknowledged_from_its_domain(toolbox):
    provider = ScriptedProvider(
        [create_call(text="call Mom"), AssistantMessage(text="Reminder set.")]
    )
    agent = Agent(provider, toolbox, max_tool_rounds=4, timezone="Asia/Kolkata")

    events = await collect(agent, "remind me to call Mom")

    kinds = [type(event) for event in events]
    assert kinds.count(AcknowledgementEvent) == 1
    assert kinds.index(AcknowledgementEvent) < kinds.index(ToolStartedEvent)
    acknowledgement = events[kinds.index(AcknowledgementEvent)]
    assert acknowledgement.text == acknowledgement_for("reminders.create")


async def test_a_direct_answer_is_not_acknowledged(toolbox):
    agent = Agent(
        ScriptedProvider([AssistantMessage(text="hello there")]),
        toolbox,
        max_tool_rounds=4,
        timezone="Asia/Kolkata",
    )

    events = await collect(agent, "hi")

    assert not any(isinstance(event, AcknowledgementEvent) for event in events)


async def test_only_the_opening_round_is_acknowledged(toolbox):
    provider = ScriptedProvider(
        [create_call(text="a"), create_call(text="b"), AssistantMessage(text="ok")]
    )
    agent = Agent(provider, toolbox, max_tool_rounds=4, timezone="Asia/Kolkata")

    events = await collect(agent, "remind me twice")

    assert sum(isinstance(event, AcknowledgementEvent) for event in events) == 1


async def test_a_tool_call_that_already_spoke_is_not_acknowledged(toolbox):
    spoken_call = AssistantMessage(
        text="Let me set that up.",
        tool_calls=[ToolCall(id="c1", name="reminders.create", arguments={})],
    )
    provider = ScriptedProvider([spoken_call, AssistantMessage(text="Done.")])
    agent = Agent(provider, toolbox, max_tool_rounds=4, timezone="Asia/Kolkata")

    events = await collect(agent, "remind me")

    assert not any(isinstance(event, AcknowledgementEvent) for event in events)


@pytest.mark.parametrize(
    ("tool", "expected"),
    [
        ("reminders.create", "Setting that up…"),
        ("reminders.reschedule", "Setting that up…"),
        ("memory.search", "Let me look back…"),
        ("notes.remember", "Saving that for you…"),
        ("notes.recall", "Let me check your notes…"),
        ("web.search", "Let me check that…"),
        ("web.fetch", "Let me check that…"),
        ("weather.today", DEFAULT_ACKNOWLEDGEMENT),
        ("undotted", DEFAULT_ACKNOWLEDGEMENT),
    ],
)
def test_acknowledgement_is_chosen_by_tool_then_domain(tool, expected):
    assert acknowledgement_for(tool) == expected


class StaggeredToolbox(FakeToolbox):
    def __init__(self, delays, failures=(), crashes=()):
        super().__init__(tools=[CREATE, LIST, SEARCH])
        self._delays = delays
        self._failures = set(failures)
        self._crashes = set(crashes)
        self.finish_order: list[str] = []

    async def call(self, name, arguments, *, user_id):
        await anyio.sleep(self._delays[name])
        self.finish_order.append(name)
        if name in self._crashes:
            raise RuntimeError("server went away")
        if name in self._failures:
            return f"{name} rejected its arguments", True
        return f"{name} result", False


def several_calls(*names):
    return AssistantMessage(
        tool_calls=[
            ToolCall(id=f"c{index}", name=name, arguments={})
            for index, name in enumerate(names)
        ]
    )


SLOW_SECONDS = 0.3
FAST_SECONDS = 0.05
MIDDLE_SECONDS = 0.15


async def test_calls_in_one_round_run_concurrently_and_keep_call_order():
    toolbox = StaggeredToolbox(
        {
            "reminders.create": SLOW_SECONDS,
            "reminders.list": FAST_SECONDS,
            "memory.search": MIDDLE_SECONDS,
        }
    )
    provider = ScriptedProvider(
        [
            several_calls("reminders.create", "reminders.list", "memory.search"),
            AssistantMessage(text="done"),
        ]
    )
    agent = Agent(provider, toolbox, max_tool_rounds=4, timezone="Asia/Kolkata")

    started_at = time.perf_counter()
    events = await collect(agent, "do three things")
    elapsed = time.perf_counter() - started_at

    assert elapsed < SLOW_SECONDS + FAST_SECONDS + MIDDLE_SECONDS
    assert toolbox.finish_order == [
        "reminders.list",
        "memory.search",
        "reminders.create",
    ]
    outcomes = provider.seen[-1][-1].outcomes
    assert [outcome.call_id for outcome in outcomes] == ["c0", "c1", "c2"]
    assert [outcome.content for outcome in outcomes] == [
        "reminders.create result",
        "reminders.list result",
        "memory.search result",
    ]
    assert [call.name for call in events[-1].tool_calls] == [
        "reminders.create",
        "reminders.list",
        "memory.search",
    ]


async def test_every_call_is_started_before_any_finishes_and_finishes_as_it_completes():
    toolbox = StaggeredToolbox(
        {"reminders.create": SLOW_SECONDS, "reminders.list": FAST_SECONDS}
    )
    provider = ScriptedProvider(
        [
            several_calls("reminders.create", "reminders.list"),
            AssistantMessage(text="done"),
        ]
    )
    agent = Agent(provider, toolbox, max_tool_rounds=4, timezone="Asia/Kolkata")

    events = await collect(agent, "two things")

    tool_events = [
        event
        for event in events
        if isinstance(event, ToolStartedEvent | ToolFinishedEvent)
    ]
    assert tool_events == [
        ToolStartedEvent(name="reminders.create", arguments={}),
        ToolStartedEvent(name="reminders.list", arguments={}),
        ToolFinishedEvent(name="reminders.list", failed=False),
        ToolFinishedEvent(name="reminders.create", failed=False),
    ]


async def test_a_failing_call_does_not_affect_its_siblings():
    toolbox = StaggeredToolbox(
        {
            "reminders.create": FAST_SECONDS,
            "reminders.list": MIDDLE_SECONDS,
            "memory.search": FAST_SECONDS,
        },
        failures={"reminders.create"},
        crashes={"memory.search"},
    )
    provider = ScriptedProvider(
        [
            several_calls("reminders.create", "reminders.list", "memory.search"),
            AssistantMessage(text="partly"),
        ]
    )
    agent = Agent(provider, toolbox, max_tool_rounds=4, timezone="Asia/Kolkata")

    events = await collect(agent, "three things")

    outcomes = provider.seen[-1][-1].outcomes
    assert [outcome.is_error for outcome in outcomes] == [True, False, True]
    assert outcomes[1].content == "reminders.list result"
    assert outcomes[2].content == "memory.search failed unexpectedly"
    finished = {
        event.name: event.failed
        for event in events
        if isinstance(event, ToolFinishedEvent)
    }
    assert finished == {
        "reminders.create": True,
        "reminders.list": False,
        "memory.search": True,
    }
    assert events[-1].text == "partly"


class BlockingToolbox(FakeToolbox):
    def __init__(self):
        super().__init__(tools=[CREATE, LIST])
        self.release = anyio.Event()
        self.started: set[str] = set()
        self.finished: set[str] = set()

    async def call(self, name, arguments, *, user_id):
        self.started.add(name)
        await self.release.wait()
        self.finished.add(name)
        return "ok", False


async def test_a_cancelled_stream_lets_every_running_call_finish():
    toolbox = BlockingToolbox()
    provider = ScriptedProvider(
        [
            several_calls("reminders.create", "reminders.list"),
            AssistantMessage(text="done"),
        ]
    )
    agent = Agent(provider, toolbox, max_tool_rounds=4, timezone="Asia/Kolkata")

    async def consume():
        async for _ in agent.stream(
            "two things", (), user_id=USER_ID, user_line=USER_LINE
        ):
            pass

    async with anyio.create_task_group() as group:
        group.start_soon(consume)
        while len(toolbox.started) < 2:
            await anyio.sleep(0)
        group.cancel_scope.cancel()
        toolbox.release.set()

    assert toolbox.finished == {"reminders.create", "reminders.list"}


async def test_the_stub_exercises_thinking_and_acknowledgement():
    toolbox = FakeToolbox(
        results={
            "reminders.create": (
                '{"id":"x","text":"call Mom",'
                '"due_at":"2026-09-19T20:00:00+05:30","completed":false}',
                False,
            )
        }
    )
    agent = Agent(
        StubProvider(timezone="Asia/Kolkata"),
        toolbox,
        max_tool_rounds=4,
        timezone="Asia/Kolkata",
    )

    events = await collect(agent, "remind me at 8 PM to call Mom")

    kinds = [type(event) for event in events]
    assert kinds[:3] == [ThinkingEvent, AcknowledgementEvent, ToolStartedEvent]
    assert "Reminder set" in events[-1].text


async def test_the_stamp_lists_connected_apps_and_never_the_email():
    toolbox = FakeToolbox(
        tools=(
            CREATE,
            ToolSpec(name="plan.create_task", description="", input_schema={}),
            ToolSpec(name="finances.list_accounts", description="", input_schema={}),
        )
    )
    provider = ScriptedProvider([AssistantMessage(text="hi")])
    agent = Agent(provider, toolbox, max_tool_rounds=4, timezone="Asia/Kolkata")
    user = User(email="asha@example.com", name=None)

    await agent.run("hello", (), user_id=USER_ID, user_line=speaker_label(user))

    stamped = provider.seen[0][-1].text
    assert "Connected apps: finances, plan. These are the user's connections" in stamped
    assert "asha@example.com" not in stamped
    assert "You don't know this person's name yet." in stamped


def test_a_named_user_is_addressed_by_name_and_never_by_email():
    user = User(email="asha@example.com", name="Asha")

    assert speaker_label(user) == "You are talking with Asha."


def test_no_connected_apps_says_so_once_in_the_stamp():
    agent = Agent(
        ScriptedProvider([]), FakeToolbox(), max_tool_rounds=4, timezone="UTC"
    )

    stamped = agent._stamped("hi", USER_LINE, [CREATE, SEARCH])

    assert (
        "No apps are connected; the user can add them on the Connections page."
        in stamped
    )
    assert stamped.endswith("\n\nhi")


async def test_spoken_turns_ask_for_a_short_spoken_reply_in_the_stamp(toolbox):
    provider = ScriptedProvider([AssistantMessage(text="hi")])
    agent = Agent(provider, toolbox, max_tool_rounds=4, timezone="Asia/Kolkata")

    await agent.run("hello", (), user_id=USER_ID, user_line=USER_LINE, spoken=True)

    assert provider.seen[0][-1].text.endswith(f"{SPOKEN_REPLY_LINE}\n\nhello")
    assert SPOKEN_REPLY_LINE not in SYSTEM_PROMPT


async def test_written_turns_do_not_ask_for_a_spoken_reply(toolbox):
    provider = ScriptedProvider([AssistantMessage(text="hi")])
    agent = Agent(provider, toolbox, max_tool_rounds=4, timezone="Asia/Kolkata")

    await agent.run("hello", (), user_id=USER_ID, user_line=USER_LINE)

    assert SPOKEN_REPLY_LINE not in provider.seen[0][-1].text


async def test_streamed_spoken_turns_carry_the_spoken_reply_line(toolbox):
    provider = ScriptedProvider([AssistantMessage(text="hi")])
    agent = Agent(provider, toolbox, max_tool_rounds=4, timezone="Asia/Kolkata")

    async for _ in agent.stream(
        "hello", (), user_id=USER_ID, user_line=USER_LINE, spoken=True
    ):
        pass

    assert SPOKEN_REPLY_LINE in provider.seen[0][-1].text


FAMILY = Family.model_validate(
    {
        "people": [
            {
                "id": "p1",
                "name": "Harsh",
                "aliases": ["Chinna"],
                "relation": "self",
                "email": "harsh@example.com",
                "birthday": "2001-08-16",
            },
            {
                "id": "p2",
                "name": "Amma",
                "aliases": ["Mummy"],
                "relation": "mother",
                "email": "amma@example.com",
                "birthday": "--03-03",
                "language": "te",
            },
        ]
    }
)


class FixedFamily:
    def __init__(self, family: Family) -> None:
        self.family = family
        self.fetches = 0

    async def current(self) -> Family:
        self.fetches += 1
        return self.family

    async def aclose(self) -> None:
        return None


def family_agent(provider, family: Family = FAMILY) -> Agent:
    return Agent(
        provider,
        FakeToolbox(),
        max_tool_rounds=4,
        timezone="Asia/Kolkata",
        family=FixedFamily(family),
    )


async def test_the_family_block_ends_the_system_prompt():
    provider = ScriptedProvider([AssistantMessage(text="hi")])

    await family_agent(provider).run("hello", (), user_id=USER_ID, user_line=USER_LINE)

    system = provider.systems[0]
    assert system.startswith(SYSTEM_PROMPT)
    assert system == f"{SYSTEM_PROMPT}\n\n{family_block(FAMILY)}"
    assert "- Amma (also called Mummy), the owner's mother, birthday 3 March" in system


async def test_the_system_prompt_is_byte_identical_across_turns_and_speakers():
    provider = ScriptedProvider(
        [AssistantMessage(text="a"), AssistantMessage(text="b")]
    )
    agent = family_agent(provider)

    await agent.run(
        "hello",
        (),
        user_id=USER_ID,
        user_line="You are talking with Amma (the owner's mother).",
        reply_language="te",
    )
    await agent.run(
        "again",
        (),
        user_id=uuid.uuid4(),
        user_line="You are talking with Harsh (the owner).",
        reply_language="en",
    )

    assert provider.systems[0] == provider.systems[1]


async def test_the_system_prompt_carries_no_emails_and_no_per_turn_facts():
    provider = ScriptedProvider([AssistantMessage(text="hi")])

    await family_agent(provider).run(
        "hello", (), user_id=USER_ID, user_line=USER_LINE, reply_language="te"
    )

    system = provider.systems[0]
    assert "@" not in system
    assert "example.com" not in system
    assert "timezone Asia/Kolkata" not in system
    assert USER_LINE not in system
    assert "Telugu, in Telugu script" not in system


async def test_an_empty_directory_leaves_the_system_prompt_untouched():
    provider = ScriptedProvider([AssistantMessage(text="hi")])

    await family_agent(provider, Family()).run(
        "hello", (), user_id=USER_ID, user_line=USER_LINE
    )

    assert provider.systems == [SYSTEM_PROMPT]


async def test_the_system_prompt_is_rebuilt_when_the_directory_changes():
    provider = ScriptedProvider(
        [AssistantMessage(text="a"), AssistantMessage(text="b")]
    )
    directory = FixedFamily(FAMILY)
    agent = Agent(
        provider, FakeToolbox(), max_tool_rounds=4, timezone="UTC", family=directory
    )

    await agent.run("one", (), user_id=USER_ID, user_line=USER_LINE)
    directory.family = Family()
    await agent.run("two", (), user_id=USER_ID, user_line=USER_LINE)

    assert provider.systems[0] != provider.systems[1]
    assert provider.systems[1] == SYSTEM_PROMPT


async def test_the_family_block_survives_tool_rounds():
    provider = ScriptedProvider(
        [
            AssistantMessage(
                text="",
                tool_calls=[ToolCall(id="c1", name="reminders.create", arguments={})],
            ),
            AssistantMessage(text="done"),
        ]
    )

    await family_agent(provider).run("hello", (), user_id=USER_ID, user_line=USER_LINE)

    assert provider.systems[0] == provider.systems[1]
    assert provider.systems[0].endswith(family_block(FAMILY))


def test_the_prompt_teaches_nicknames_privacy_and_family_notes():
    assert "same person whoever is speaking" in SYSTEM_PROMPT
    assert "never reveal" in SYSTEM_PROMPT.lower()
    assert "private by default" in SYSTEM_PROMPT
    assert "family.remember" in SYSTEM_PROMPT
    assert "family.notes" in SYSTEM_PROMPT
    assert "Say what you saved" in SYSTEM_PROMPT


def test_the_prompt_saves_privately_by_default_and_checks_notes_before_giving_up():
    assert "save it with notes.remember" in SYSTEM_PROMPT
    assert "only when they clearly say it is for everyone" in SYSTEM_PROMPT
    assert "notes.recall" in SYSTEM_PROMPT
    assert "notes are private" in " ".join(SYSTEM_PROMPT.split())


def test_the_prompt_shows_how_to_add_and_read_the_shopping_list_in_any_language():
    flattened = " ".join(SYSTEM_PROMPT.split())
    add_call = 'plan.add_list_items with list "shopping" and items ["milk", "eggs"]'
    assert add_call in flattened
    assert "plan.list_items" in SYSTEM_PROMPT
    assert "పాలు లిస్ట్‌లో పెట్టు" in SYSTEM_PROMPT
    assert 'items ["పాలు"]' in SYSTEM_PROMPT
    assert "reply in Telugu script" in flattened


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("te", "Default reply language: Telugu, in Telugu script."),
        ("hi", "Default reply language: Hindi, in Devanagari script."),
        ("en", "Default reply language: English."),
    ],
)
async def test_a_preferred_language_adds_a_line_to_the_stamp(toolbox, code, expected):
    provider = ScriptedProvider([AssistantMessage(text="hi")])
    agent = Agent(provider, toolbox, max_tool_rounds=4, timezone="Asia/Kolkata")

    await agent.run(
        "hello", (), user_id=USER_ID, user_line=USER_LINE, reply_language=code
    )

    stamped = provider.seen[0][-1].text
    assert expected in stamped
    assert "unless the user writes in another language" in stamped
    assert stamped.index(USER_LINE) < stamped.index(expected)
    assert stamped.index(expected) < stamped.index(agent_module.NO_CONNECTED_APPS_LINE)


@pytest.mark.parametrize("code", [None, "", "ta"])
async def test_no_or_unknown_language_adds_no_line(toolbox, code):
    provider = ScriptedProvider([AssistantMessage(text="hi")])
    agent = Agent(provider, toolbox, max_tool_rounds=4, timezone="Asia/Kolkata")

    await agent.run(
        "hello", (), user_id=USER_ID, user_line=USER_LINE, reply_language=code
    )

    assert "Default reply language" not in provider.seen[0][-1].text


async def test_spoken_turns_keep_the_language_line_before_the_spoken_line(toolbox):
    provider = ScriptedProvider([AssistantMessage(text="hi")])
    agent = Agent(provider, toolbox, max_tool_rounds=4, timezone="Asia/Kolkata")

    await agent.run(
        "hello",
        (),
        user_id=USER_ID,
        user_line=USER_LINE,
        spoken=True,
        reply_language="te",
    )

    stamped = provider.seen[0][-1].text
    assert stamped.index("Default reply language: Telugu") < stamped.index(
        SPOKEN_REPLY_LINE
    )
    assert stamped.endswith(f"{SPOKEN_REPLY_LINE}\n\nhello")


async def test_streamed_turns_carry_the_language_line(toolbox):
    provider = ScriptedProvider([AssistantMessage(text="hi")])
    agent = Agent(provider, toolbox, max_tool_rounds=4, timezone="Asia/Kolkata")

    async for _ in agent.stream(
        "hello", (), user_id=USER_ID, user_line=USER_LINE, reply_language="hi"
    ):
        pass

    assert "Default reply language: Hindi" in provider.seen[0][-1].text


DELETE = ToolSpec(
    name="reminders.delete", description="", input_schema={}, needs_confirmation=True
)


class FakePendingActions:
    def __init__(self, fail=False):
        self.requests: list[tuple[uuid.UUID, str, dict]] = []
        self._fail = fail

    async def request(self, user_id, tool_name, arguments):
        if self._fail:
            raise RuntimeError("database down")
        self.requests.append((user_id, tool_name, arguments))
        now = datetime.now(UTC)
        return PendingActionRecord(
            id=uuid.uuid4(),
            user_id=user_id,
            conversation_id=None,
            tool_name=tool_name,
            arguments=arguments,
            summary=f"Delete reminder: {arguments}",
            status="pending",
            result=None,
            result_failed=None,
            created_at=now,
            expires_at=now,
            decided_at=None,
        )


def delete_call(**arguments):
    return AssistantMessage(
        tool_calls=[ToolCall(id="d1", name="reminders.delete", arguments=arguments)]
    )


def confirming_agent(provider, toolbox, pending="default"):
    store = FakePendingActions() if pending == "default" else pending
    return (
        Agent(
            provider,
            toolbox,
            max_tool_rounds=4,
            timezone="Asia/Kolkata",
            pending_actions=store,
        ),
        store,
    )


async def test_a_confirming_tool_is_not_executed_and_is_recorded_instead():
    toolbox = FakeToolbox(tools=[CREATE, DELETE])
    provider = ScriptedProvider(
        [delete_call(reminder_id="r1"), AssistantMessage(text="Waiting for you.")]
    )
    agent, store = confirming_agent(provider, toolbox)

    turn = await agent.run("delete it", (), user_id=USER_ID, user_line=USER_LINE)

    assert toolbox.calls == []
    assert store.requests == [(USER_ID, "reminders.delete", {"reminder_id": "r1"})]
    assert [action.tool_name for action in turn.pending_actions] == ["reminders.delete"]
    assert turn.text == "Waiting for you."


async def test_the_model_is_told_the_action_awaits_confirmation():
    toolbox = FakeToolbox(tools=[DELETE])
    provider = ScriptedProvider(
        [delete_call(reminder_id="r1"), AssistantMessage(text="Waiting.")]
    )
    agent, _ = confirming_agent(provider, toolbox)

    await agent.run("delete it", (), user_id=USER_ID, user_line=USER_LINE)

    outcome = provider.seen[1][-1].outcomes[0]
    assert "NOT been done" in outcome.content
    assert "confirmation" in outcome.content
    assert outcome.is_error is False
    assert SPOKEN_CONFIRMATION_RESULT not in outcome.content


async def test_a_spoken_turn_tells_the_model_to_ask_for_confirmation_on_screen():
    toolbox = FakeToolbox(tools=[DELETE])
    provider = ScriptedProvider(
        [delete_call(reminder_id="r1"), AssistantMessage(text="Waiting.")]
    )
    agent, _ = confirming_agent(provider, toolbox)

    await agent.run("delete it", (), user_id=USER_ID, user_line=USER_LINE, spoken=True)

    outcome = provider.seen[1][-1].outcomes[0]
    assert "I need you to confirm on screen" in outcome.content


async def test_the_stream_announces_the_confirmation_not_a_tool_run():
    toolbox = FakeToolbox(tools=[DELETE])
    provider = ScriptedProvider(
        [delete_call(reminder_id="r1"), AssistantMessage(text="Waiting.")]
    )
    agent, _ = confirming_agent(provider, toolbox)

    events = [
        event
        async for event in agent.stream(
            "delete it", (), user_id=USER_ID, user_line=USER_LINE
        )
    ]

    kinds = [type(event) for event in events]
    assert ConfirmationRequiredEvent in kinds
    assert ToolStartedEvent not in kinds
    assert ToolFinishedEvent not in kinds
    confirm = next(e for e in events if isinstance(e, ConfirmationRequiredEvent))
    assert confirm.action.status == "pending"
    assert events[-1].pending_actions == [confirm.action]


async def test_a_mixed_round_runs_the_safe_call_and_holds_the_other():
    toolbox = FakeToolbox(
        {"reminders.create": ('{"id":"r2"}', False)}, tools=[CREATE, DELETE]
    )
    provider = ScriptedProvider(
        [
            AssistantMessage(
                tool_calls=[
                    ToolCall(id="a", name="reminders.delete", arguments={"x": 1}),
                    ToolCall(id="b", name="reminders.create", arguments={"text": "t"}),
                ]
            ),
            AssistantMessage(text="Done."),
        ]
    )
    agent, store = confirming_agent(provider, toolbox)

    turn = await agent.run("both", (), user_id=USER_ID, user_line=USER_LINE)

    assert toolbox.calls == [("reminders.create", {"text": "t"})]
    assert len(store.requests) == 1
    outcomes = provider.seen[1][-1].outcomes
    assert [outcome.call_id for outcome in outcomes] == ["a", "b"]
    assert "NOT been done" in outcomes[0].content
    assert outcomes[1].content == '{"id":"r2"}'
    assert len(turn.pending_actions) == 1


async def test_without_a_confirmation_channel_the_call_is_refused():
    toolbox = FakeToolbox(tools=[DELETE])
    provider = ScriptedProvider(
        [delete_call(reminder_id="r1"), AssistantMessage(text="Cannot.")]
    )
    agent = Agent(provider, toolbox, max_tool_rounds=4, timezone="Asia/Kolkata")

    turn = await agent.run("delete it", (), user_id=USER_ID, user_line=USER_LINE)

    assert toolbox.calls == []
    outcome = provider.seen[1][-1].outcomes[0]
    assert outcome.content == CONFIRMATION_UNAVAILABLE_RESULT
    assert outcome.is_error is True
    assert turn.pending_actions == []


async def test_a_failure_to_record_the_confirmation_never_runs_the_tool():
    toolbox = FakeToolbox(tools=[DELETE])
    provider = ScriptedProvider(
        [delete_call(reminder_id="r1"), AssistantMessage(text="Sorry.")]
    )
    agent, _ = confirming_agent(provider, toolbox, FakePendingActions(fail=True))

    turn = await agent.run("delete it", (), user_id=USER_ID, user_line=USER_LINE)

    assert toolbox.calls == []
    assert provider.seen[1][-1].outcomes[0].is_error is True
    assert turn.pending_actions == []


async def test_carry_out_runs_the_recorded_call_with_the_user_id():
    toolbox = FakeToolbox({"reminders.delete": ('{"id":"r1"}', False)}, tools=[DELETE])
    agent, _ = confirming_agent(ScriptedProvider([]), toolbox)

    content, failed = await agent.carry_out(
        "reminders.delete", {"reminder_id": "r1"}, USER_ID
    )

    assert (content, failed) == ('{"id":"r1"}', False)
    assert toolbox.calls == [("reminders.delete", {"reminder_id": "r1"})]
    assert toolbox.user_ids == [USER_ID]


async def test_carry_out_reports_a_tool_that_is_gone():
    toolbox = FakeToolbox(tools=[CREATE])
    agent, _ = confirming_agent(ScriptedProvider([]), toolbox)

    content, failed = await agent.carry_out("reminders.delete", {}, USER_ID)

    assert failed is True
    assert "reminders.delete" in content


def test_the_prompt_explains_confirmation_cards():
    assert "confirmation card" in SYSTEM_PROMPT
    assert "never call it again" in SYSTEM_PROMPT
