import asyncio
import json
import uuid
from contextlib import AsyncExitStack
from typing import Any, Protocol

from ved_backend.connections import PRESETS
from ved_backend.tools.toolbox import (
    PLAN,
    ConnectionSource,
    open_remote,
    render_result,
)

HOME_ADMIN = next(preset.name for preset in PRESETS if preset.id == "home-admin")
CALL_TIMEOUT_SECONDS = 20.0

READ_ONLY_TOOLS: dict[str, frozenset[str]] = {
    PLAN: frozenset({"list_my_tasks", "my_due_reminders"}),
    HOME_ADMIN: frozenset({"machines_status", "recent_deploys"}),
}


class ConnectionUnavailableError(LookupError):
    def __init__(self, name: str) -> None:
        super().__init__(f"No enabled connection named {name!r}")
        self.name = name


class ToolNotReadOnlyError(PermissionError):
    def __init__(self, connection: str, tool: str) -> None:
        super().__init__(f"{connection}.{tool} is not on the briefing's read-only list")


class RemoteToolError(RuntimeError):
    pass


class RemoteTools(Protocol):
    async def call(
        self,
        user_id: uuid.UUID,
        connection: str,
        tool: str,
        arguments: dict[str, Any] | None = None,
    ) -> Any: ...


class ConnectionRemoteTools:
    def __init__(self, connections: ConnectionSource) -> None:
        self._connections = connections

    async def call(
        self,
        user_id: uuid.UUID,
        connection: str,
        tool: str,
        arguments: dict[str, Any] | None = None,
    ) -> Any:
        if tool not in READ_ONLY_TOOLS.get(connection, frozenset()):
            raise ToolNotReadOnlyError(connection, tool)
        target = next(
            (
                candidate
                for candidate in await self._connections(user_id)
                if candidate.name == connection
            ),
            None,
        )
        if target is None:
            raise ConnectionUnavailableError(connection)
        async with asyncio.timeout(CALL_TIMEOUT_SECONDS):
            async with AsyncExitStack() as stack:
                client = await open_remote(target, stack)
                result = await client.call_tool(tool, arguments or {})
        if result.is_error:
            raise RemoteToolError(f"{connection}.{tool} reported an error")
        return json.loads(render_result(result))
