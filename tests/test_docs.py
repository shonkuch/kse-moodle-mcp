"""The generated tool reference must match the code."""

import pytest

from moodle_mcp.docgen import DOC_PATH, render

pytestmark = pytest.mark.anyio


async def test_tools_reference_is_up_to_date() -> None:
    assert DOC_PATH.read_text(encoding="utf-8") == await render(), (
        "docs/tools.md is stale; run: uv run python -m moodle_mcp.docgen"
    )
