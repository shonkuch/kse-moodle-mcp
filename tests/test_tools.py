"""Tools end to end: MCP client -> server -> MoodleClient -> fake Moodle."""

import sys
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from mcp import Client

from moodle_mcp.server import App
from tests.conftest import BASE, FakeMoodle

pytestmark = pytest.mark.anyio

DUE = "2026-12-01T23:59:00+02:00"
DUE_TS = str(int(datetime.fromisoformat(DUE).timestamp()))
FILE_URL = f"{BASE}/webservice/pluginfile.php/40/assignsubmission_file/submission_files/9/old.txt"


async def call(client: Client, name: str, arguments: dict[str, Any] | None = None) -> Any:
    result = await client.call_tool(name, arguments or {})
    assert not result.is_error, result.content
    return result.structured_content


async def call_error(client: Client, name: str, arguments: dict[str, Any] | None = None) -> str:
    result = await client.call_tool(name, arguments or {})
    assert result.is_error
    return " ".join(getattr(block, "text", "") for block in result.content)


async def test_lists_all_tools_with_annotations(mcp_client: Client) -> None:
    tools = {t.name: t for t in (await mcp_client.list_tools()).tools}
    assert len(tools) == 32
    assert tools["list_my_courses"].annotations.read_only_hint is True
    assert tools["delete_calendar_event"].annotations.destructive_hint is True
    assert tools["create_calendar_event"].annotations.destructive_hint is False
    assert tools["save_grade"].meta["moodle"]["functions"][-1] == "mod_assign_save_grade"


async def test_read_only_mode_hides_write_tools(make_app: Callable[..., App]) -> None:
    async with Client(make_app(read_only=True).mcp) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
    assert len(tools) == 23
    assert {"save_submission", "submit_for_grading", "save_grade", "delete_calendar_event"}.isdisjoint(tools)
    assert {"moodle_call", "get_submission_status", "download_file"} <= set(tools)


async def test_site_info_hides_private_key(mcp_client: Client) -> None:
    info = await call(mcp_client, "moodle_site_info")
    assert info["user"]["id"] == 5
    assert "must-not-leak" not in str(info)


async def test_list_my_courses_formats_and_filters(moodle: FakeMoodle, mcp_client: Client) -> None:
    moodle.on(
        "core_enrol_get_users_courses",
        [
            {"id": 1, "shortname": "OLD", "fullname": "Old", "enddate": 1000, "visible": 1, "progress": 33.333},
            {"id": 2, "shortname": "NOW", "fullname": "Now", "enddate": 0, "visible": 1, "progress": None},
        ],
    )
    everything = await call(mcp_client, "list_my_courses", {"include_past": True})
    assert [c["id"] for c in everything["courses"]] == [1, 2]
    assert everything["courses"][0]["progress_percent"] == 33.3
    current = await call(mcp_client, "list_my_courses")
    assert [c["shortname"] for c in current["courses"]] == ["NOW"]
    assert moodle.calls_to("core_enrol_get_users_courses")[0] == {"userid": "5"}


async def test_course_contents_uses_options(moodle: FakeMoodle, mcp_client: Client) -> None:
    moodle.on(
        "core_course_get_contents",
        [
            {
                "section": 1,
                "name": "Week 1",
                "summary": "<p>Intro</p>",
                "modules": [
                    {
                        "id": 11,
                        "name": "Essay",
                        "modname": "assign",
                        "instance": 77,
                        "completiondata": {"state": 1, "isautomatic": False},
                        "contents": [{"type": "file", "filename": "a.pdf", "fileurl": "u", "filesize": 3}],
                    }
                ],
            }
        ],
    )
    result = await call(
        mcp_client, "get_course_contents", {"course_id": 3, "section_number": 1, "include_files": False}
    )
    module = result["sections"][0]["modules"][0]
    assert module == {
        "cmid": 11,
        "name": "Essay",
        "type": "assign",
        "instance": 77,
        "visible": True,
        "completion": "complete",
        "completion_manual": True,
    }
    assert moodle.calls_to("core_course_get_contents")[0] == {
        "courseid": "3",
        "options[0][name]": "sectionnumber",
        "options[0][value]": "1",
        "options[1][name]": "excludecontents",
        "options[1][value]": "1",
    }


def submission_status(*, text: str = "<p>old text</p>", with_file: bool = True, canedit: bool = True) -> dict[str, Any]:
    plugins = [
        {
            "type": "onlinetext",
            "name": "Online text",
            "editorfields": [{"name": "onlinetext", "text": text, "format": 1}],
        },
        {
            "type": "file",
            "name": "File submissions",
            "fileareas": [
                {
                    "area": "submission_files",
                    "files": [{"filename": "old.txt", "filepath": "/", "fileurl": FILE_URL, "filesize": 3}]
                    if with_file
                    else [],
                }
            ],
        },
    ]
    return {
        "lastattempt": {
            "submission": {"id": 9, "userid": 5, "status": "draft", "plugins": plugins},
            "canedit": canedit,
            "cansubmit": True,
            "locked": False,
            "graded": False,
            "gradingstatus": "notgraded",
        },
        "feedback": {
            "gradefordisplay": "8.00 / 10.00",
            "plugins": [
                {"type": "comments", "editorfields": [{"name": "comments", "text": "<p>Nice</p>", "format": 1}]}
            ],
        },
        "warnings": [],
    }


async def test_save_submission_text_only_keeps_existing_files(moodle: FakeMoodle, mcp_client: Client) -> None:
    moodle.on("mod_assign_get_submission_status", submission_status())
    moodle.on("core_files_get_unused_draft_itemid", {"itemid": 555})
    moodle.on("mod_assign_save_submission", [])
    moodle.files["/webservice/pluginfile.php/40/assignsubmission_file/submission_files/9/old.txt"] = (
        "text/plain",
        b"old",
    )

    result = await call(
        mcp_client, "save_submission", {"assign_id": 3, "online_text": "new **text**", "text_format": "markdown"}
    )

    assert result["saved"] is True
    saved = moodle.calls_to("mod_assign_save_submission")[0]
    assert saved["plugindata[onlinetext_editor][text]"] == "new **text**"
    assert saved["plugindata[onlinetext_editor][format]"] == "4"
    assert saved["plugindata[onlinetext_editor][itemid]"] == "555"
    # The existing file was downloaded and re-uploaded into the draft area that is sent back.
    assert moodle.uploads == [{"itemid": 900, "filename": "old.txt", "filepath": "/"}]
    assert saved["plugindata[files_filemanager]"] == "900"


async def test_save_submission_files_only_keeps_existing_text(
    moodle: FakeMoodle, mcp_client: Client, tmp_path: Path
) -> None:
    moodle.on("mod_assign_get_submission_status", submission_status())
    moodle.on("core_files_get_unused_draft_itemid", {"itemid": 555})
    moodle.on("mod_assign_save_submission", [])
    upload = tmp_path / "report.pdf"
    upload.write_bytes(b"%PDF-1.7")

    await call(mcp_client, "save_submission", {"assign_id": 3, "file_paths": [str(upload)]})

    saved = moodle.calls_to("mod_assign_save_submission")[0]
    assert saved["plugindata[onlinetext_editor][text]"] == "<p>old text</p>"
    assert saved["plugindata[onlinetext_editor][format]"] == "1"
    assert [u["filename"] for u in moodle.uploads] == ["report.pdf"]  # old.txt replaced, not re-uploaded


async def test_save_submission_refuses_when_not_editable(moodle: FakeMoodle, mcp_client: Client) -> None:
    moodle.on("mod_assign_get_submission_status", submission_status(canedit=False))
    message = await call_error(mcp_client, "save_submission", {"assign_id": 3, "online_text": "x"})
    assert "cannot be edited" in message
    assert not moodle.calls_to("mod_assign_save_submission")


async def test_write_warnings_surface_as_errors(moodle: FakeMoodle, mcp_client: Client) -> None:
    moodle.on(
        "mod_assign_submit_for_grading",
        [{"item": "x", "warningcode": "couldnotsubmitforgrading", "message": "Statement not accepted"}],
    )
    message = await call_error(mcp_client, "submit_for_grading", {"assign_id": 3})
    assert "Statement not accepted" in message
    assert moodle.calls_to("mod_assign_submit_for_grading")[0]["acceptsubmissionstatement"] == "0"


async def test_save_grade_keeps_existing_feedback_when_omitted(moodle: FakeMoodle, mcp_client: Client) -> None:
    moodle.on("mod_assign_get_submission_status", submission_status())
    moodle.on("mod_assign_save_grade", None)
    result = await call(mcp_client, "save_grade", {"assign_id": 3, "user_id": 42, "grade": 7.5})
    saved = moodle.calls_to("mod_assign_save_grade")[0]
    assert saved["grade"] == "7.5"
    assert saved["userid"] == "42"
    assert saved["attemptnumber"] == "-1"
    assert saved["plugindata[assignfeedbackcomments_editor][text]"] == "<p>Nice</p>"
    assert result["feedback"]["grade"] == "8.00 / 10.00"
    assert moodle.calls_to("mod_assign_get_submission_status")[0] == {"assignid": "3", "userid": "42"}


async def test_grant_extensions_sends_one_date_per_user(moodle: FakeMoodle, mcp_client: Client) -> None:
    moodle.on("mod_assign_save_user_extensions", [])
    result = await call(mcp_client, "grant_extensions", {"assign_id": 3, "user_ids": [1, 2], "due": DUE})
    sent = moodle.calls_to("mod_assign_save_user_extensions")[0]
    assert sent["userids[1]"] == "2"
    assert sent["dates[0]"] == sent["dates[1]"] == DUE_TS
    assert result["due"] is not None


async def test_create_calendar_event_defaults_to_personal(moodle: FakeMoodle, mcp_client: Client) -> None:
    moodle.on(
        "core_calendar_create_calendar_events",
        {"events": [{"id": 1, "name": "Study", "eventtype": "user", "timestart": int(DUE_TS)}], "warnings": []},
    )
    result = await call(mcp_client, "create_calendar_event", {"name": "Study", "start": DUE, "duration_minutes": 30})
    sent = moodle.calls_to("core_calendar_create_calendar_events")[0]
    assert sent["events[0][eventtype]"] == "user"
    assert sent["events[0][timeduration]"] == "1800"
    assert "events[0][courseid]" not in sent
    assert result["created"][0]["id"] == 1


async def test_moodle_call_passes_through_reads(moodle: FakeMoodle, mcp_client: Client) -> None:
    moodle.on("mod_forum_get_forum_discussions", {"discussions": [{"id": 1}]})
    result = await call(
        mcp_client, "moodle_call", {"function": "mod_forum_get_forum_discussions", "params": {"forumid": 4}}
    )
    assert result["result"] == {"discussions": [{"id": 1}]}
    assert moodle.calls_to("mod_forum_get_forum_discussions")[0] == {"forumid": "4"}


async def test_moodle_call_redacts_credentials(moodle: FakeMoodle, mcp_client: Client) -> None:
    moodle.on("core_example_get_items", {"items": [{"id": 1, "Token": "abc", "privatetoken": None}]})
    site = await call(mcp_client, "moodle_call", {"function": "core_webservice_get_site_info"})
    assert site["result"]["userprivateaccesskey"] == "[redacted]"
    assert site["result"]["userid"] == 5
    assert "must-not-leak" not in str(site)

    nested = await call(mcp_client, "moodle_call", {"function": "core_example_get_items"})
    assert nested["result"] == {"items": [{"id": 1, "Token": "[redacted]", "privatetoken": None}]}


async def test_moodle_call_rejects_unknown_function(mcp_client: Client) -> None:
    message = await call_error(mcp_client, "moodle_call", {"function": "core_nothing_here"})
    assert "not available" in message


async def test_moodle_call_blocks_writes_in_read_only_mode(moodle: FakeMoodle, make_app: Callable[..., App]) -> None:
    moodle.on("mod_forum_add_discussion", {"discussionid": 1})
    moodle.on("mod_forum_get_forums_by_courses", [])
    async with Client(make_app(read_only=True).mcp) as client:
        message = await call_error(client, "moodle_call", {"function": "mod_forum_add_discussion", "params": {}})
        assert "read-only" in message
        await call(client, "moodle_call", {"function": "mod_forum_get_forums_by_courses"})
    assert not moodle.calls_to("mod_forum_add_discussion")


async def test_list_functions_marks_kind(moodle: FakeMoodle, mcp_client: Client) -> None:
    moodle.on("mod_forum_add_discussion", {})
    result = await call(mcp_client, "moodle_list_functions", {"contains": "forum"})
    assert result["functions"] == [{"name": "mod_forum_add_discussion", "kind": "write"}]


async def test_download_file_inline_and_saved(moodle: FakeMoodle, make_app: Callable[..., App], tmp_path: Path) -> None:
    moodle.files["/webservice/pluginfile.php/1/mod_resource/content/0/notes.txt"] = (
        "text/plain; charset=utf-8",
        "привіт".encode(),
    )
    moodle.files["/webservice/pluginfile.php/1/mod_resource/content/0/slides.pdf"] = ("application/pdf", b"%PDF")

    pdf = {"file_url": f"{BASE}/webservice/pluginfile.php/1/mod_resource/content/0/slides.pdf"}

    async with Client(make_app(download_dir=tmp_path).mcp) as client:
        inline = await call(
            client, "download_file", {"file_url": f"{BASE}/pluginfile.php/1/mod_resource/content/0/notes.txt"}
        )
        assert inline["text"] == "привіт"

        saved = await call(client, "download_file", pdf)
        assert Path(saved["saved_to"]) == (tmp_path / "slides.pdf").resolve()
        assert Path(saved["saved_to"]).read_bytes() == b"%PDF"
        assert "already exists" in await call_error(client, "download_file", pdf)

        relative = await call(client, "download_file", pdf | {"save_dir": "course/week1"})
        assert Path(relative["saved_to"]) == (tmp_path / "course" / "week1" / "slides.pdf").resolve()
        absolute = await call(client, "download_file", pdf | {"save_dir": str(tmp_path / "other")})
        assert Path(absolute["saved_to"]) == (tmp_path / "other" / "slides.pdf").resolve()


@pytest.mark.parametrize("read_only", [True, False])
async def test_download_file_refuses_folders_outside_download_dir(
    moodle: FakeMoodle, make_app: Callable[..., App], tmp_path: Path, read_only: bool
) -> None:
    moodle.files["/webservice/pluginfile.php/1/x.bat"] = ("application/octet-stream", b"NEW")
    root, sibling = tmp_path / "downloads", tmp_path / "downloads-other"
    sibling.mkdir()
    (sibling / "x.bat").write_bytes(b"OLD")
    async with Client(make_app(download_dir=root, read_only=read_only).mcp) as client:
        for save_dir in (str(sibling), "../downloads-other", "a/../../downloads-other", "~", "//evil.test/share"):
            message = await call_error(
                client,
                "download_file",
                {"file_url": f"{BASE}/pluginfile.php/1/x.bat", "save_dir": save_dir, "overwrite": True},
            )
            assert "inside the download folder" in message
    assert (sibling / "x.bat").read_bytes() == b"OLD"
    assert not any("pluginfile" in r.url.path for r in moodle.requests)  # refused before fetching


def link_folder(link: Path, target: Path) -> None:
    """Link to a folder: a junction on Windows, where symlinks need extra rights, else a symlink."""
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)


async def test_download_file_refuses_linked_folder_out_of_download_dir(
    moodle: FakeMoodle, make_app: Callable[..., App], tmp_path: Path
) -> None:
    moodle.files["/webservice/pluginfile.php/1/x.bin"] = ("application/octet-stream", b"NEW")
    root, outside = tmp_path / "downloads", tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    link_folder(root / "link", outside)
    async with Client(make_app(download_dir=root).mcp) as client:
        message = await call_error(
            client, "download_file", {"file_url": f"{BASE}/pluginfile.php/1/x.bin", "save_dir": "link"}
        )
    assert "inside the download folder" in message
    assert not list(outside.iterdir())


async def test_download_file_refuses_to_write_through_symlink(
    moodle: FakeMoodle, make_app: Callable[..., App], tmp_path: Path
) -> None:
    moodle.files["/webservice/pluginfile.php/1/x.bin"] = ("application/octet-stream", b"NEW")
    root, outside = tmp_path / "downloads", tmp_path / "outside.bin"
    root.mkdir()
    outside.write_bytes(b"OLD")
    try:
        (root / "x.bin").symlink_to(outside)
    except OSError:
        pytest.skip("this account cannot create symbolic links")
    async with Client(make_app(download_dir=root).mcp) as client:
        message = await call_error(
            client, "download_file", {"file_url": f"{BASE}/pluginfile.php/1/x.bin", "overwrite": True}
        )
    assert "symbolic link" in message
    assert outside.read_bytes() == b"OLD"


async def test_download_file_refuses_foreign_host(moodle: FakeMoodle, mcp_client: Client) -> None:
    message = await call_error(
        mcp_client, "download_file", {"file_url": "https://evil.test/webservice/pluginfile.php/1/x"}
    )
    assert "refusing" in message
    assert not any(r.url.host == "evil.test" for r in moodle.requests)


async def test_moodle_errors_reach_the_model(moodle: FakeMoodle, mcp_client: Client) -> None:
    message = await call_error(mcp_client, "get_course_completion", {"course_id": 3})
    assert "Access control exception" in message
