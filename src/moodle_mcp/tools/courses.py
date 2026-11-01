"""Courses, course contents and people."""

import time
from typing import Annotated, Any

from pydantic import Field

from moodle_mcp.client import MoodleClient
from moodle_mcp.errors import MoodleError
from moodle_mcp.formatting import compact, files, html_to_text, iso
from moodle_mcp.registry import Registrar
from moodle_mcp.tools._params import CourseId, CourseModuleId, UserIds

# completiondata.state values.
COMPLETION_STATES = {0: "incomplete", 1: "complete", 2: "complete_pass", 3: "complete_fail"}


def course_summary(raw: dict[str, Any]) -> dict[str, Any]:
    return compact(
        {
            "id": raw.get("id"),
            "shortname": raw.get("shortname"),
            "fullname": raw.get("fullname") or raw.get("displayname"),
            "category": raw.get("categoryname"),
            "category_id": raw.get("category") if isinstance(raw.get("category"), int) else raw.get("categoryid"),
            "visible": bool(raw["visible"]) if "visible" in raw else None,
            "start": iso(raw.get("startdate")),
            "end": iso(raw.get("enddate")),
            "progress_percent": round(raw["progress"], 1) if isinstance(raw.get("progress"), int | float) else None,
            "completed": raw.get("completed"),
            "last_access": iso(raw.get("lastaccess")),
            "enrolled_users": raw.get("enrolledusercount"),
            "favourite": raw.get("isfavourite") or None,
        }
    )


def register(reg: Registrar, client: MoodleClient) -> None:
    @reg.read(title="My courses", functions=["core_enrol_get_users_courses"])
    async def list_my_courses(
        include_past: Annotated[bool, Field(description="Also list courses whose end date has passed.")] = False,
        include_hidden: Annotated[bool, Field(description="Also list courses hidden from students.")] = True,
    ) -> dict[str, Any]:
        """List the courses the logged-in user is enrolled in, with progress and dates.

        By default only current courses (no end date, or ending in the future); set include_past for all.
        """
        raw = await client.call("core_enrol_get_users_courses", {"userid": await client.user_id()})
        now = time.time()
        courses = [
            c
            for c in raw or []
            if (include_past or not c.get("enddate") or c["enddate"] > now) and (include_hidden or c.get("visible", 1))
        ]
        return {"count": len(courses), "courses": [course_summary(c) for c in courses]}

    @reg.read(title="Search courses", functions=["core_course_search_courses"])
    async def search_courses(
        query: Annotated[str, Field(min_length=2, description="Text to search in course names and summaries.")],
        page: Annotated[int, Field(ge=0, description="Zero-based page number.")] = 0,
        per_page: Annotated[int, Field(ge=1, le=100)] = 20,
    ) -> dict[str, Any]:
        """Search the whole site's course catalogue (not only your enrolments)."""
        raw = await client.call(
            "core_course_search_courses",
            {"criterianame": "search", "criteriavalue": query, "page": page, "perpage": per_page},
        )
        return {
            "total": raw.get("total"),
            "courses": [
                course_summary(c) | compact({"summary": html_to_text(c.get("summary"), 300)})
                for c in raw.get("courses", [])
            ],
        }

    @reg.read(title="Course details", functions=["core_course_get_courses_by_field"])
    async def get_course(course_id: CourseId) -> dict[str, Any]:
        """Show one course: names, dates, format, summary and teachers (contacts)."""
        raw = await client.call("core_course_get_courses_by_field", {"field": "id", "value": course_id})
        courses = raw.get("courses") or []
        if not courses:
            raise MoodleError(f"course {course_id} not found or not visible to you")
        c = courses[0]
        return course_summary(c) | compact(
            {
                "format": c.get("format"),
                "summary": html_to_text(c.get("summary")),
                "contacts": [{"id": p.get("id"), "fullname": p.get("fullname")} for p in c.get("contacts", [])],
                "enrolment_methods": c.get("enrollmentmethods"),
                "files": files(c.get("overviewfiles")),
            }
        )

    @reg.read(title="Course contents", functions=["core_course_get_contents"])
    async def get_course_contents(
        course_id: CourseId,
        section_number: Annotated[
            int | None, Field(ge=0, description="Only this section (0 is the top/general section).")
        ] = None,
        include_files: Annotated[bool, Field(description="List files attached to resources and folders.")] = True,
        include_descriptions: Annotated[bool, Field(description="Include section and activity descriptions.")] = False,
    ) -> dict[str, Any]:
        """List a course's sections and activities (cmid, type, instance id, completion, dates, files).

        `instance` is the id the module's own functions want (e.g. an assignment id); `cmid` is the
        course module id used by completion tools.
        """
        options: list[dict[str, Any]] = []
        if section_number is not None:
            options.append({"name": "sectionnumber", "value": section_number})
        if not include_files:
            options.append({"name": "excludecontents", "value": True})
        raw = await client.call("core_course_get_contents", {"courseid": course_id, "options": options})
        sections = []
        for s in raw or []:
            modules = []
            for m in s.get("modules", []):
                completion = m.get("completiondata") or {}
                modules.append(
                    compact(
                        {
                            "cmid": m.get("id"),
                            "name": m.get("name"),
                            "type": m.get("modname"),
                            "instance": m.get("instance"),
                            "url": m.get("url"),
                            "visible": bool(m.get("uservisible", m.get("visible", 1))),
                            "availability": html_to_text(m.get("availabilityinfo"), 300),
                            "completion": COMPLETION_STATES.get(completion["state"]) if "state" in completion else None,
                            "completion_manual": (not completion.get("isautomatic")) if completion else None,
                            "dates": [
                                {"label": d.get("label"), "at": iso(d.get("timestamp"))} for d in m.get("dates", [])
                            ],
                            "description": html_to_text(m.get("description"), 1000) if include_descriptions else None,
                            "files": files(c for c in m.get("contents", []) if c.get("type") == "file")
                            if include_files
                            else None,
                            "links": [c.get("fileurl") for c in m.get("contents", []) if c.get("type") == "url"]
                            if include_files
                            else None,
                        }
                    )
                )
            sections.append(
                compact(
                    {
                        "number": s.get("section"),
                        "name": s.get("name"),
                        "visible": bool(s.get("uservisible", s.get("visible", 1))),
                        "summary": html_to_text(s.get("summary"), 1000) if include_descriptions else None,
                        "modules": modules,
                    }
                )
            )
        return {"course_id": course_id, "sections": sections}

    @reg.read(title="Course module", functions=["core_course_get_course_module"])
    async def get_course_module(cmid: CourseModuleId) -> dict[str, Any]:
        """Resolve a course module id (cmid) to its course, type, instance id and section."""
        cm = (await client.call("core_course_get_course_module", {"cmid": cmid}))["cm"]
        return compact(
            {
                "cmid": cm.get("id"),
                "course_id": cm.get("course"),
                "type": cm.get("modname"),
                "instance": cm.get("instance"),
                "name": cm.get("name"),
                "section_number": cm.get("sectionnum"),
                "visible": bool(cm.get("visible", 1)),
                "completion_enabled": bool(cm.get("completion")),
            }
        )

    @reg.read(title="Course participants", functions=["core_enrol_get_enrolled_users"])
    async def list_course_participants(
        course_id: CourseId,
        role: Annotated[
            str | None, Field(description="Only users with this role shortname, e.g. 'student' or 'editingteacher'.")
        ] = None,
        limit: Annotated[int, Field(ge=1, le=1000)] = 200,
        offset: Annotated[int, Field(ge=0)] = 0,
    ) -> dict[str, Any]:
        """List people enrolled in a course with their roles, groups and last access."""
        raw = await client.call(
            "core_enrol_get_enrolled_users",
            {
                "courseid": course_id,
                "options": [
                    {"name": "limitfrom", "value": offset},
                    {"name": "limitnumber", "value": limit},
                    {"name": "userfields", "value": "id,fullname,email,roles,groups,lastcourseaccess"},
                ],
            },
        )
        users = []
        for u in raw or []:
            roles = [r.get("shortname") for r in u.get("roles", [])]
            if role and role not in roles:
                continue
            users.append(
                compact(
                    {
                        "id": u.get("id"),
                        "fullname": u.get("fullname"),
                        "email": u.get("email"),
                        "roles": roles,
                        "groups": [g.get("name") for g in u.get("groups", [])],
                        "last_course_access": iso(u.get("lastcourseaccess")),
                    }
                )
            )
        return {"course_id": course_id, "count": len(users), "offset": offset, "users": users}

    @reg.read(title="User profiles", functions=["core_user_get_users_by_field"])
    async def get_users(user_ids: UserIds) -> dict[str, Any]:
        """Look up users by id (name, email, department, last access), as far as you may see them."""
        raw = await client.call("core_user_get_users_by_field", {"field": "id", "values": user_ids})
        return {
            "users": [
                compact(
                    {
                        "id": u.get("id"),
                        "fullname": u.get("fullname"),
                        "email": u.get("email"),
                        "department": u.get("department"),
                        "institution": u.get("institution"),
                        "city": u.get("city"),
                        "country": u.get("country"),
                        "first_access": iso(u.get("firstaccess")),
                        "last_access": iso(u.get("lastaccess")),
                        "description": html_to_text(u.get("description"), 500),
                    }
                )
                for u in raw or []
            ]
        }
