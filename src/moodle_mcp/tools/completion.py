"""Activity and course completion."""

from typing import Annotated, Any

from pydantic import Field

from moodle_mcp.client import MoodleClient, raise_on_warnings
from moodle_mcp.formatting import compact, iso
from moodle_mcp.registry import Registrar
from moodle_mcp.tools._params import CourseId, CourseModuleId, OptionalUserId
from moodle_mcp.tools.courses import COMPLETION_STATES

TRACKING = {0: "none", 1: "manual", 2: "automatic"}


def register(reg: Registrar, client: MoodleClient) -> None:
    @reg.read(
        title="Activity completion",
        functions=["core_completion_get_activities_completion_status", "core_course_get_contents"],
    )
    async def get_activities_completion(course_id: CourseId, user_id: OptionalUserId = None) -> dict[str, Any]:
        """Show which activities of a course are complete, and which can be ticked off by hand."""
        target = user_id or await client.user_id()
        raw = await client.call(
            "core_completion_get_activities_completion_status", {"courseid": course_id, "userid": target}
        )
        contents = await client.call(
            "core_course_get_contents",
            {"courseid": course_id, "options": [{"name": "excludecontents", "value": True}]},
        )
        names = {m["id"]: m.get("name") for s in contents or [] for m in s.get("modules", [])}
        statuses = [
            compact(
                {
                    "cmid": s.get("cmid"),
                    "name": names.get(s.get("cmid")),
                    "type": s.get("modname"),
                    "state": COMPLETION_STATES.get(s.get("state", 0)),
                    "tracking": TRACKING.get(s.get("tracking", 0)),
                    "completed_at": iso(s.get("timecompleted")),
                    "overridden_by": s.get("overrideby"),
                    "rules": [
                        {
                            "rule": d.get("rulename"),
                            "status": COMPLETION_STATES.get((d.get("rulevalue") or {}).get("status", 0)),
                            "description": (d.get("rulevalue") or {}).get("description"),
                        }
                        for d in s.get("details", [])
                    ],
                }
            )
            for s in raw.get("statuses", [])
        ]
        return {"course_id": course_id, "user_id": target, "activities": statuses}

    @reg.read(title="Course completion", functions=["core_completion_get_course_completion_status"])
    async def get_course_completion(course_id: CourseId, user_id: OptionalUserId = None) -> dict[str, Any]:
        """Show course completion criteria and their status (fails if the course has no criteria set)."""
        target = user_id or await client.user_id()
        raw = await client.call(
            "core_completion_get_course_completion_status", {"courseid": course_id, "userid": target}
        )
        status = raw.get("completionstatus") or {}
        return {
            "course_id": course_id,
            "user_id": target,
            "completed": status.get("completed"),
            "aggregation": {1: "all", 2: "any"}.get(status.get("aggregation", 0)),
            "criteria": [
                compact(
                    {
                        "type": c.get("title"),
                        "status": c.get("status"),
                        "complete": c.get("complete"),
                        "completed_at": iso(c.get("timecompleted")),
                        "requirement": (c.get("details") or {}).get("requirement"),
                        "criteria": (c.get("details") or {}).get("criteria"),
                    }
                )
                for c in status.get("completions", [])
            ],
        }

    @reg.write(
        title="Mark activity complete",
        functions=["core_completion_update_activity_completion_status_manually"],
        destructive=False,
        idempotent=True,
    )
    async def set_activity_completion(
        cmid: CourseModuleId,
        completed: Annotated[bool, Field(description="true to mark done, false to mark not done.")],
    ) -> dict[str, Any]:
        """Tick an activity done (or undone) yourself. Only works for activities with manual completion."""
        function = "core_completion_update_activity_completion_status_manually"
        raw = await client.call(function, {"cmid": cmid, "completed": completed})
        raise_on_warnings(function, raw)
        return {"cmid": cmid, "completed": completed, "ok": bool(raw.get("status"))}
