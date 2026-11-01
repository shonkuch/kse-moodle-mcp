"""Gradebook reads."""

from typing import Annotated, Any

from pydantic import Field

from moodle_mcp.client import MoodleClient
from moodle_mcp.formatting import compact, html_to_text
from moodle_mcp.registry import Registrar
from moodle_mcp.tools._params import CourseId, OptionalUserId


def grade_item(raw: dict[str, Any]) -> dict[str, Any]:
    name = raw.get("itemname") or ("Course total" if raw.get("itemtype") == "course" else None)
    return compact(
        {
            "id": raw.get("id"),
            "name": name,
            "type": raw.get("itemtype"),
            "module": raw.get("itemmodule"),
            "cmid": raw.get("cmid"),
            "grade": raw.get("gradeformatted"),
            "raw_grade": raw.get("graderaw"),
            "min": raw.get("grademin"),
            "max": raw.get("grademax"),
            "range": raw.get("rangeformatted"),
            "percentage": raw.get("percentageformatted"),
            "weight": raw.get("weightformatted"),
            "feedback": html_to_text(raw.get("feedback"), 2000),
            "hidden": raw.get("gradeishidden") or None,
            "locked": raw.get("locked") or None,
        }
    )


def register(reg: Registrar, client: MoodleClient) -> None:
    @reg.read(
        title="Course grades overview",
        functions=["gradereport_overview_get_course_grades", "core_enrol_get_users_courses"],
    )
    async def get_course_grades_overview() -> dict[str, Any]:
        """Show your final grade in every enrolled course."""
        user_id = await client.user_id()
        raw = await client.call("gradereport_overview_get_course_grades", {"userid": user_id})
        courses = {c["id"]: c for c in await client.call("core_enrol_get_users_courses", {"userid": user_id}) or []}
        return {
            "grades": [
                compact(
                    {
                        "course_id": g.get("courseid"),
                        "course": (courses.get(g.get("courseid")) or {}).get("shortname"),
                        "grade": g.get("grade"),
                        "raw_grade": g.get("rawgrade"),
                        "rank": g.get("rank"),
                    }
                )
                for g in raw.get("grades", [])
            ]
        }

    @reg.read(title="Grade items", functions=["gradereport_user_get_grade_items"])
    async def get_grade_items(
        course_id: CourseId,
        user_id: OptionalUserId = None,
        all_users: Annotated[
            bool, Field(description="Teachers: every participant's grades (ignores user_id). Can be large.")
        ] = False,
    ) -> dict[str, Any]:
        """Show the gradebook items of a course (each activity's grade, range, weight and feedback)."""
        target = 0 if all_users else user_id or await client.user_id()
        raw = await client.call("gradereport_user_get_grade_items", {"courseid": course_id, "userid": target})
        return {
            "course_id": course_id,
            "users": [
                {
                    "user_id": u.get("userid"),
                    "fullname": u.get("userfullname"),
                    "items": [grade_item(i) for i in u.get("gradeitems", [])],
                }
                for u in raw.get("usergrades", [])
            ],
        }
