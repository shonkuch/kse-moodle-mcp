"""Assignment grading from the teacher side."""

from datetime import datetime
from typing import Annotated, Any

from pydantic import Field

from moodle_mcp.client import MoodleClient, raise_on_warnings
from moodle_mcp.formatting import TEXT_FORMATS, compact, iso, to_timestamp
from moodle_mcp.registry import Registrar
from moodle_mcp.tools._params import AssignId, TextFormat, UserId, UserIds
from moodle_mcp.tools.assignments import get_status_raw, status_summary, submission_summary


def register(reg: Registrar, client: MoodleClient) -> None:
    @reg.read(title="Assignment participants", functions=["mod_assign_list_participants"])
    async def list_assignment_participants(
        assign_id: AssignId,
        needs_grading_only: Annotated[
            bool, Field(description="Only participants whose submission needs grading.")
        ] = False,
        search: Annotated[str, Field(description="Filter by name or other identity fields.")] = "",
        group_id: Annotated[int, Field(ge=0, description="Only this group; 0 for all.")] = 0,
        limit: Annotated[int, Field(ge=0, le=2000, description="0 for no limit.")] = 0,
        offset: Annotated[int, Field(ge=0)] = 0,
    ) -> dict[str, Any]:
        """List an assignment's participants with submission and grading flags (teacher view)."""
        raw = await client.call(
            "mod_assign_list_participants",
            {
                "assignid": assign_id,
                "groupid": group_id,
                "filter": search,
                "skip": offset,
                "limit": limit,
                "onlyids": False,
                "includeenrolments": False,
            },
        )
        people = [
            compact(
                {
                    "id": p.get("id"),
                    "fullname": p.get("fullname"),
                    "email": p.get("email"),
                    "submitted": p.get("submitted"),
                    "needs_grading": p.get("requiregrading"),
                    "submission_status": p.get("submissionstatus"),
                    "extension_granted": p.get("grantedextension"),
                    "group": p.get("groupname"),
                }
            )
            for p in raw or []
            if not needs_grading_only or p.get("requiregrading")
        ]
        return {"assign_id": assign_id, "count": len(people), "participants": people}

    @reg.read(title="All submissions", functions=["mod_assign_get_submissions"])
    async def list_submissions(
        assign_id: AssignId,
        status: Annotated[str | None, Field(description="Only this status: new, draft, submitted, reopened.")] = None,
        since: Annotated[datetime | None, Field(description="Only submissions modified after this time.")] = None,
        text_limit: Annotated[
            int, Field(ge=0, le=20000, description="Max characters of online text per submission.")
        ] = 1500,
    ) -> dict[str, Any]:
        """List every participant's latest submission for an assignment, with text and file links (teacher view)."""
        raw = await client.call(
            "mod_assign_get_submissions",
            {
                "assignmentids": [assign_id],
                "status": status or "",
                "since": to_timestamp(since) if since else 0,
            },
        )
        submissions = [
            submission_summary(s, text_limit=text_limit)
            for a in raw.get("assignments", [])
            for s in a.get("submissions", [])
        ]
        return {
            "assign_id": assign_id,
            "count": len(submissions),
            "submissions": submissions,
            "warnings": [w.get("message") for w in raw.get("warnings", [])],
        }

    @reg.read(title="Assignment grades", functions=["mod_assign_get_grades"])
    async def list_assignment_grades(
        assign_id: AssignId,
        since: Annotated[datetime | None, Field(description="Only grades changed after this time.")] = None,
    ) -> dict[str, Any]:
        """List the grades given in an assignment (user, grade, grader, when)."""
        raw = await client.call(
            "mod_assign_get_grades",
            {"assignmentids": [assign_id], "since": to_timestamp(since) if since else 0},
        )
        grades = [
            compact(
                {
                    "user_id": g.get("userid"),
                    "grade": g.get("grade"),
                    "attempt": g.get("attemptnumber"),
                    "grader_id": g.get("grader"),
                    "modified": iso(g.get("timemodified")),
                }
            )
            for a in raw.get("assignments", [])
            for g in a.get("grades", [])
        ]
        return {"assign_id": assign_id, "count": len(grades), "grades": grades}

    @reg.write(
        title="Grade a submission",
        functions=["mod_assign_get_submission_status", "mod_assign_save_grade"],
        destructive=True,
        idempotent=True,
    )
    async def save_grade(
        assign_id: AssignId,
        user_id: UserId,
        grade: Annotated[
            float,
            Field(
                ge=0,
                description="Points up to the assignment's max_grade; for a scale, the 1-based scale item index.",
            ),
        ],
        feedback: Annotated[
            str | None, Field(description="Feedback comment. Omit to keep the existing comment unchanged.")
        ] = None,
        feedback_format: TextFormat = "html",
        attempt_number: Annotated[int, Field(ge=-1, description="-1 for the latest attempt.")] = -1,
        reopen_attempt: Annotated[
            bool, Field(description="Allow another attempt (only when the assignment reopens attempts manually).")
        ] = False,
        workflow_state: Annotated[
            str | None,
            Field(description="Marking workflow state, e.g. 'inmarking', 'readyforrelease', 'released'."),
        ] = None,
        apply_to_team: Annotated[bool, Field(description="For team submissions, grade every team member.")] = False,
    ) -> dict[str, Any]:
        """Set or overwrite a participant's grade and feedback comment for an assignment.

        Rubric/marking-guide (advanced) grading is not supported here; use moodle_call with
        mod_assign_save_grade and advancedgradingdata for that.
        """
        status = await get_status_raw(client, assign_id, user_id)
        plugins = {p.get("type"): p for p in (status.get("feedback") or {}).get("plugins", [])}
        if feedback is None:
            fields = (plugins.get("comments") or {}).get("editorfields") or [{}]
            comment = {"text": fields[0].get("text", ""), "format": fields[0].get("format", 1)}
        else:
            comment = {"text": feedback, "format": TEXT_FORMATS[feedback_format]}
        await client.call(
            "mod_assign_save_grade",
            {
                "assignmentid": assign_id,
                "userid": user_id,
                "grade": grade,
                "attemptnumber": attempt_number,
                "addattempt": reopen_attempt,
                "workflowstate": workflow_state or "",
                "applytoall": apply_to_team,
                "plugindata": {"assignfeedbackcomments_editor": comment},
            },
        )
        after = status_summary(await get_status_raw(client, assign_id, user_id))
        return {"saved": True, "assign_id": assign_id, "user_id": user_id, "feedback": after.get("feedback")}

    @reg.write(
        title="Lock or unlock submissions",
        functions=["mod_assign_lock_submissions", "mod_assign_unlock_submissions"],
        destructive=False,
        idempotent=True,
    )
    async def set_submissions_locked(
        assign_id: AssignId,
        user_ids: UserIds,
        locked: Annotated[
            bool, Field(description="true to stop these users changing their submission, false to allow it.")
        ],
    ) -> dict[str, Any]:
        """Lock (prevent changes to) or unlock participants' submissions."""
        function = "mod_assign_lock_submissions" if locked else "mod_assign_unlock_submissions"
        result = await client.call(function, {"assignmentid": assign_id, "userids": user_ids})
        raise_on_warnings(function, result)
        return {"assign_id": assign_id, "user_ids": user_ids, "locked": locked}

    @reg.write(
        title="Revert submissions to draft",
        functions=["mod_assign_revert_submissions_to_draft"],
        destructive=True,
        idempotent=True,
    )
    async def revert_submissions_to_draft(assign_id: AssignId, user_ids: UserIds) -> dict[str, Any]:
        """Return submitted work to draft so the participants can edit and resubmit it."""
        function = "mod_assign_revert_submissions_to_draft"
        result = await client.call(function, {"assignmentid": assign_id, "userids": user_ids})
        raise_on_warnings(function, result)
        return {"assign_id": assign_id, "user_ids": user_ids, "reverted": True}

    @reg.write(
        title="Grant extensions",
        functions=["mod_assign_save_user_extensions"],
        destructive=False,
        idempotent=True,
    )
    async def grant_extensions(
        assign_id: AssignId,
        user_ids: UserIds,
        due: Annotated[
            datetime, Field(description="New due date for these users (ISO 8601; local time if no offset).")
        ],
    ) -> dict[str, Any]:
        """Give participants a personal extended due date for an assignment."""
        timestamp = to_timestamp(due)
        function = "mod_assign_save_user_extensions"
        result = await client.call(
            function,
            {"assignmentid": assign_id, "userids": user_ids, "dates": [timestamp] * len(user_ids)},
        )
        raise_on_warnings(function, result)
        return {"assign_id": assign_id, "user_ids": user_ids, "due": iso(timestamp)}
