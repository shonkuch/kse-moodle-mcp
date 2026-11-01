"""Read-only smoke test against the real Moodle configured in .env.

Opt-in: ``uv run pytest -m live -s``. The server is built with read_only=True, so write tools are
not even registered, and only read tools are called. Each check prints a one-line summary.
"""

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from mcp import Client

from moodle_mcp.config import Settings
from moodle_mcp.server import create_app

pytestmark = [pytest.mark.live, pytest.mark.anyio]

ENV_FILE = Path(__file__).resolve().parents[2] / ".env"


@pytest.fixture(scope="module")
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(scope="module")
async def live() -> AsyncIterator[Client]:
    if not ENV_FILE.is_file():
        pytest.skip(f"no {ENV_FILE}")
    app = create_app(Settings(_env_file=ENV_FILE, read_only=True))
    async with Client(app.mcp) as client:
        yield client


async def read(client: Client, name: str, arguments: dict[str, Any] | None = None) -> Any:
    result = await client.call_tool(name, arguments or {})
    text = " ".join(getattr(b, "text", "") for b in result.content)
    assert not result.is_error, f"{name}: {text}"
    data = result.structured_content
    print(f"\n  {name}({arguments or ''}) -> {len(str(data))} chars")
    return data


async def test_read_tools_against_live_site(live: Client) -> None:
    tools = {t.name for t in (await live.list_tools()).tools}
    assert "save_grade" not in tools

    info = await read(live, "moodle_site_info")
    assert info["read_only"] is True

    courses = (await read(live, "list_my_courses"))["courses"]
    assert courses, "account has no courses"
    course_id = courses[0]["id"]

    await read(live, "get_course", {"course_id": course_id})
    await read(live, "get_course_contents", {"course_id": course_id, "include_files": False})
    await read(live, "list_course_participants", {"course_id": course_id, "limit": 5})
    await read(live, "search_courses", {"query": courses[0]["shortname"][:6], "per_page": 3})

    assignments = await read(live, "list_assignments", {"course_ids": [course_id]})
    first = next((a for c in assignments["courses"] for a in c["assignments"]), None)
    if first:
        await read(live, "get_submission_status", {"assign_id": first["id"]})
        await read(live, "get_course_module", {"cmid": first["cmid"]})

    await read(live, "get_course_grades_overview")
    await read(live, "get_grade_items", {"course_id": course_id})
    await read(live, "get_deadlines", {"days_ahead": 30})
    upcoming = await read(live, "get_upcoming_events")
    if upcoming["events"]:
        await read(live, "get_calendar_event", {"event_id": upcoming["events"][0]["id"]})
    await read(live, "get_activities_completion", {"course_id": course_id})

    functions = await read(live, "moodle_list_functions", {"contains": "mod_forum"})
    assert functions["count"] > 0
    await read(live, "moodle_call", {"function": "core_course_get_categories", "params": {"addsubcategories": False}})
    blocked = await live.call_tool("moodle_call", {"function": "core_calendar_delete_calendar_events", "params": {}})
    assert blocked.is_error
