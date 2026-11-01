"""Assignments from the student side: read them, edit a submission, submit it for grading."""

import asyncio
from collections.abc import Iterable
from pathlib import Path
from typing import Annotated, Any

from pydantic import Field

from moodle_mcp.client import MoodleClient, raise_on_warnings
from moodle_mcp.errors import MoodleError
from moodle_mcp.formatting import TEXT_FORMATS, compact, files, html_to_text, iso
from moodle_mcp.registry import Registrar
from moodle_mcp.tools._params import AssignId, OptionalUserId, TextFormat


def plugin_content(plugins: Iterable[dict[str, Any]] | None, *, text_limit: int | None = 4000) -> dict[str, Any]:
    """Collapse submission/feedback plugin data into ``{type: {text, files}}``."""
    out: dict[str, Any] = {}
    for plugin in plugins or []:
        entry = compact(
            {
                "text": "\n\n".join(
                    html_to_text(field.get("text"), text_limit) for field in plugin.get("editorfields", [])
                ).strip(),
                "files": [f for area in plugin.get("fileareas", []) for f in files(area.get("files"))],
            }
        )
        if entry:
            out[plugin.get("type", "?")] = entry
    return out


def submission_summary(raw: dict[str, Any] | None, *, text_limit: int | None = 4000) -> dict[str, Any] | None:
    if not raw:
        return None
    return compact(
        {
            "id": raw.get("id"),
            "user_id": raw.get("userid"),
            "status": raw.get("status"),
            "attempt": raw.get("attemptnumber"),
            "group_id": raw.get("groupid") or None,
            "created": iso(raw.get("timecreated")),
            "modified": iso(raw.get("timemodified")),
            "grading_status": raw.get("gradingstatus"),
            "content": plugin_content(raw.get("plugins"), text_limit=text_limit),
        }
    )


def assignment_summary(raw: dict[str, Any], *, include_intro: bool) -> dict[str, Any]:
    configs = {(c["subtype"], c["plugin"], c["name"]): c["value"] for c in raw.get("configs", [])}
    submission_types = sorted(
        plugin
        for (subtype, plugin, name), value in configs.items()
        if subtype == "assignsubmission" and name == "enabled" and value == "1" and plugin != "comments"
    )
    grade = raw.get("grade")
    return compact(
        {
            "id": raw.get("id"),
            "cmid": raw.get("cmid"),
            "course_id": raw.get("course"),
            "name": raw.get("name"),
            "opens": iso(raw.get("allowsubmissionsfromdate")),
            "due": iso(raw.get("duedate")),
            "cutoff": iso(raw.get("cutoffdate")),
            "grading_due": iso(raw.get("gradingduedate")),
            "max_grade": grade if isinstance(grade, int | float) and grade > 0 else None,
            "scale_id": -grade if isinstance(grade, int | float) and grade < 0 else None,
            "submission_types": submission_types,
            "max_files": _int(configs.get(("assignsubmission", "file", "maxfilesubmissions"))),
            "max_file_bytes": _int(configs.get(("assignsubmission", "file", "maxsubmissionsizebytes"))) or None,
            "accepted_file_types": configs.get(("assignsubmission", "file", "filetypeslist")) or None,
            "word_limit": _int(configs.get(("assignsubmission", "onlinetext", "wordlimit"))) or None,
            "drafts_enabled": bool(raw.get("submissiondrafts")),
            "requires_submission_statement": bool(raw.get("requiresubmissionstatement")),
            "submission_statement": html_to_text(raw.get("submissionstatement"), 1000)
            if raw.get("requiresubmissionstatement")
            else None,
            "team_submission": bool(raw.get("teamsubmission")) or None,
            "max_attempts": raw.get("maxattempts"),
            "time_limit_seconds": raw.get("timelimit") or None,
            "intro": html_to_text(raw.get("intro"), 3000) if include_intro else None,
            "intro_files": files(raw.get("introattachments")) if include_intro else None,
        }
    )


def _read_local_files(paths: list[str]) -> list[tuple[str, bytes]]:
    out = []
    for raw in paths:
        path = Path(raw).expanduser()
        if not path.is_file():
            raise MoodleError(f"not a file: {path}")
        out.append((path.name, path.read_bytes()))
    return out


def _int(value: str | None) -> int | None:
    try:
        return int(value) if value is not None else None
    except ValueError:
        return None


def status_summary(raw: dict[str, Any]) -> dict[str, Any]:
    last = raw.get("lastattempt") or {}
    feedback = raw.get("feedback") or {}
    team = last.get("teamsubmission")
    return compact(
        {
            "submission": submission_summary(last.get("submission")),
            "team_submission": submission_summary(team) if team else None,
            "submissions_enabled": last.get("submissionsenabled"),
            "can_edit": last.get("canedit"),
            "can_submit": last.get("cansubmit"),
            "locked": last.get("locked"),
            "graded": last.get("graded"),
            "grading_status": last.get("gradingstatus"),
            "extension_due": iso(last.get("extensionduedate")),
            "feedback": compact(
                {
                    "grade": feedback.get("gradefordisplay") and html_to_text(feedback["gradefordisplay"], 200),
                    "graded": iso(feedback.get("gradeddate")),
                    "grader_id": (feedback.get("grade") or {}).get("grader"),
                    "content": plugin_content(feedback.get("plugins")),
                }
            ),
            "previous_attempts": len(raw.get("previousattempts") or []) or None,
            "warnings": [w.get("message") for w in raw.get("warnings", [])],
        }
    )


async def get_status_raw(client: MoodleClient, assign_id: int, user_id: int | None = None) -> dict[str, Any]:
    params: dict[str, Any] = {"assignid": assign_id}
    if user_id:
        params["userid"] = user_id
    result: dict[str, Any] = await client.call("mod_assign_get_submission_status", params)
    return result


def register(reg: Registrar, client: MoodleClient) -> None:
    settings = client.settings

    @reg.read(title="Assignments", functions=["mod_assign_get_assignments"])
    async def list_assignments(
        course_ids: Annotated[
            list[int] | None, Field(description="Courses to list; omit for every course you are enrolled in.")
        ] = None,
        assign_ids: Annotated[list[int] | None, Field(description="Keep only these assignment ids.")] = None,
        include_intro: Annotated[bool, Field(description="Include the description and its attached files.")] = False,
    ) -> dict[str, Any]:
        """List assignments with due dates, grading limits and allowed submission types."""
        raw = await client.call("mod_assign_get_assignments", {"courseids": course_ids or []})
        courses = []
        for course in raw.get("courses", []):
            items = [
                assignment_summary(a, include_intro=include_intro)
                for a in course.get("assignments", [])
                if not assign_ids or a.get("id") in assign_ids
            ]
            if items:
                courses.append({"course_id": course.get("id"), "course": course.get("shortname"), "assignments": items})
        return {"courses": courses, "warnings": [w.get("message") for w in raw.get("warnings", [])]}

    @reg.read(title="Submission status", functions=["mod_assign_get_submission_status"])
    async def get_submission_status(assign_id: AssignId, user_id: OptionalUserId = None) -> dict[str, Any]:
        """Show a submission's status, its text and files, whether it can still be edited, and feedback.

        Pass user_id (as a teacher) to see another participant's submission.
        """
        return {"assign_id": assign_id} | status_summary(await get_status_raw(client, assign_id, user_id))

    @reg.write(
        title="Save assignment submission",
        functions=[
            "mod_assign_get_submission_status",
            "core_files_get_unused_draft_itemid",
            "mod_assign_save_submission",
        ],
        destructive=True,
        idempotent=True,
    )
    async def save_submission(
        assign_id: AssignId,
        online_text: Annotated[
            str | None, Field(description="New online text. Omit to keep the current text unchanged.")
        ] = None,
        text_format: TextFormat = "html",
        file_paths: Annotated[
            list[str] | None,
            Field(
                description="Local paths (on the machine running this server) to upload. Omit to keep current files."
            ),
        ] = None,
        keep_existing_files: Annotated[
            bool, Field(description="With file_paths: keep the files already submitted and add the new ones.")
        ] = False,
    ) -> dict[str, Any]:
        """Create or update your own submission (online text and/or files) as a draft.

        Parts you do not pass are kept: the current text and files are sent back to Moodle unchanged.
        Passing file_paths replaces the submitted files unless keep_existing_files is true.
        This does not submit for grading when the assignment uses drafts; call submit_for_grading next.
        """
        if online_text is None and not file_paths:
            raise MoodleError("pass online_text and/or file_paths")
        uploads = await asyncio.to_thread(_read_local_files, file_paths or [])

        status = await get_status_raw(client, assign_id)
        last = status.get("lastattempt") or {}
        if not last.get("canedit"):
            raise MoodleError(
                "this submission cannot be edited (submitted, locked, closed, or submissions disabled)",
                function="mod_assign_save_submission",
            )
        submission = last.get("submission") or last.get("teamsubmission") or {}
        current = {p.get("type"): p for p in submission.get("plugins", [])}

        plugindata: dict[str, Any] = {}
        if "onlinetext" in current:
            fields = current["onlinetext"].get("editorfields") or [{}]
            draft = await client.call("core_files_get_unused_draft_itemid")
            plugindata["onlinetext_editor"] = {
                "text": online_text if online_text is not None else fields[0].get("text", ""),
                "format": TEXT_FORMATS[text_format] if online_text is not None else fields[0].get("format", 1),
                "itemid": draft["itemid"],
            }
        elif online_text is not None:
            raise MoodleError("this assignment does not accept online text")

        if "file" in current:
            existing = [
                f for area in current["file"].get("fileareas", []) for f in area.get("files", []) if f.get("filename")
            ]
            item_id = 0
            if not uploads or keep_existing_files:
                for f in existing:
                    downloaded = await client.download(f["fileurl"], max_bytes=settings.max_download_bytes)
                    item_id = await client.upload_file(
                        f["filename"], downloaded.content, item_id=item_id, filepath=f.get("filepath") or "/"
                    )
            for name, content in uploads:
                item_id = await client.upload_file(name, content, item_id=item_id)
            if not item_id:
                item_id = (await client.call("core_files_get_unused_draft_itemid"))["itemid"]
            plugindata["files_filemanager"] = item_id
        elif uploads:
            raise MoodleError("this assignment does not accept file submissions")

        result = await client.call("mod_assign_save_submission", {"assignmentid": assign_id, "plugindata": plugindata})
        raise_on_warnings("mod_assign_save_submission", result)
        return {"saved": True, "assign_id": assign_id} | status_summary(await get_status_raw(client, assign_id))

    @reg.write(title="Submit for grading", functions=["mod_assign_submit_for_grading"], destructive=True)
    async def submit_for_grading(
        assign_id: AssignId,
        accept_submission_statement: Annotated[
            bool,
            Field(
                description=(
                    "Set true only after the user agrees to the assignment's submission statement "
                    "(see list_assignments: requires_submission_statement)."
                )
            ),
        ] = False,
    ) -> dict[str, Any]:
        """Submit your draft submission for grading. After this you usually cannot edit it any more."""
        result = await client.call(
            "mod_assign_submit_for_grading",
            {"assignmentid": assign_id, "acceptsubmissionstatement": accept_submission_statement},
        )
        raise_on_warnings("mod_assign_submit_for_grading", result)
        return {"submitted": True, "assign_id": assign_id} | status_summary(await get_status_raw(client, assign_id))
