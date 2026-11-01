"""Builds the MCP server: one Moodle client, every tool group, and the read-only switch."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

import httpx
from mcp.server.mcpserver import MCPServer

from moodle_mcp import __version__
from moodle_mcp.client import MoodleClient
from moodle_mcp.config import Settings
from moodle_mcp.registry import Registrar, ToolInfo
from moodle_mcp.tools import register_all

INSTRUCTIONS = """\
Tools for one Moodle site, acting as one logged-in user.

Ids: courses use `course_id`; activities have a course module id (`cmid`, used by completion tools)
and an instance id (`instance`, e.g. the assignment id that assignment tools call `assign_id`).
get_course_contents and list_assignments show both. Times are ISO 8601 in the server's local zone;
time inputs accept ISO 8601 and assume local time without an offset.

Start with list_my_courses or get_deadlines. Write tools change real data on the site: say what you
are about to change and get the user's go-ahead first, especially for submit_for_grading,
save_grade and delete_calendar_event. For anything without a dedicated tool, find a function with
moodle_list_functions and call it with moodle_call.
"""


@dataclass(slots=True)
class App:
    mcp: MCPServer[Any]
    client: MoodleClient
    tools: list[ToolInfo]


def create_app(settings: Settings, *, transport: httpx.AsyncBaseTransport | None = None) -> App:
    client = MoodleClient(settings, transport=transport)

    @asynccontextmanager
    async def lifespan(_: MCPServer[Any]) -> AsyncIterator[None]:
        try:
            yield None
        finally:
            await client.aclose()

    mcp: MCPServer[Any] = MCPServer(
        name="moodle",
        title="Moodle",
        description="Read and write a Moodle site through its REST web services.",
        instructions=INSTRUCTIONS
        + ("\nThis server is read-only: write tools are disabled.\n" if settings.read_only else ""),
        website_url=settings.url,
        version=__version__,
        lifespan=lifespan,
    )
    registrar = Registrar(mcp, settings.read_only)
    register_all(registrar, client)
    return App(mcp, client, registrar.registered)
