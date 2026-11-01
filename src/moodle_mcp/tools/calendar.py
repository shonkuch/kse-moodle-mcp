"""Calendar: deadlines, upcoming events, personal events."""

import time
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import Field

from moodle_mcp.client import MoodleClient, raise_on_warnings
from moodle_mcp.formatting import TEXT_FORMATS, compact, html_to_text, iso, to_timestamp
from moodle_mcp.registry import Registrar
from moodle_mcp.tools._params import CourseId, TextFormat

EventId = Annotated[int, Field(gt=0, description="Calendar event id.")]


def event_summary(raw: dict[str, Any], *, include_description: bool) -> dict[str, Any]:
    course = raw.get("course") or {}
    action = raw.get("action") or {}
    start, duration = raw.get("timestart"), raw.get("timeduration") or 0
    return compact(
        {
            "id": raw.get("id"),
            "name": raw.get("name"),
            "type": raw.get("eventtype"),
            "course_id": course.get("id") or raw.get("courseid") or None,
            "course": course.get("shortname"),
            "module": raw.get("modulename"),
            "instance": raw.get("instance"),
            "start": iso(start),
            "end": iso(start + duration) if start and duration else None,
            "overdue": raw.get("overdue") or None,
            "action": action.get("name") if action.get("actionable") else None,
            "url": raw.get("url") or raw.get("viewurl"),
            "location": raw.get("location"),
            "repeat_id": raw.get("repeatid") or None,
            "can_edit": raw.get("canedit"),
            "can_delete": raw.get("candelete"),
            "description": html_to_text(raw.get("description"), 1500) if include_description else None,
        }
    )


def register(reg: Registrar, client: MoodleClient) -> None:
    @reg.read(title="Deadlines", functions=["core_calendar_get_action_events_by_timesort"])
    async def get_deadlines(
        days_ahead: Annotated[int, Field(ge=1, le=365)] = 30,
        overdue_days: Annotated[
            int, Field(ge=0, le=365, description="Also include items overdue up to this many days.")
        ] = 0,
        search: Annotated[str | None, Field(description="Only events whose name contains this text.")] = None,
        limit: Annotated[int, Field(ge=1, le=50)] = 50,
    ) -> dict[str, Any]:
        """List things you need to act on (due assignments, quizzes closing, etc.), soonest first."""
        now = int(time.time())
        raw = await client.call(
            "core_calendar_get_action_events_by_timesort",
            {
                "timesortfrom": now - overdue_days * 86400,
                "timesortto": now + days_ahead * 86400,
                "limitnum": limit,
                "searchvalue": search,
                "limittononsuspendedevents": True,
            },
        )
        events = [event_summary(e, include_description=False) for e in raw.get("events", [])]
        return {"count": len(events), "events": events}

    @reg.read(title="Upcoming events", functions=["core_calendar_get_calendar_upcoming_view"])
    async def get_upcoming_events(
        course_id: Annotated[int | None, Field(gt=0, description="Only this course's events.")] = None,
        include_descriptions: bool = False,
    ) -> dict[str, Any]:
        """List upcoming calendar events (site, course, group and personal) as in Moodle's Upcoming view."""
        params: dict[str, Any] = {"courseid": course_id} if course_id else {}
        raw = await client.call("core_calendar_get_calendar_upcoming_view", params)
        events = [event_summary(e, include_description=include_descriptions) for e in raw.get("events", [])]
        return {"count": len(events), "events": events}

    @reg.read(title="Calendar event", functions=["core_calendar_get_calendar_event_by_id"])
    async def get_calendar_event(event_id: EventId) -> dict[str, Any]:
        """Show one calendar event in full, including its description."""
        raw = await client.call("core_calendar_get_calendar_event_by_id", {"eventid": event_id})
        return event_summary(raw.get("event") or {}, include_description=True)

    @reg.write(title="Create calendar event", functions=["core_calendar_create_calendar_events"], destructive=False)
    async def create_calendar_event(
        name: Annotated[str, Field(min_length=1, max_length=255)],
        start: Annotated[datetime, Field(description="Start time (ISO 8601; local time if no offset).")],
        duration_minutes: Annotated[int, Field(ge=0, description="0 for an event without duration.")] = 0,
        description: str = "",
        description_format: TextFormat = "plain",
        event_type: Annotated[
            Literal["user", "course", "group"],
            Field(description="'user' is a personal event; course/group events need editing rights."),
        ] = "user",
        course_id: Annotated[CourseId | None, Field(description="Required for course and group events.")] = None,
        group_id: Annotated[int | None, Field(gt=0, description="Required for group events.")] = None,
        repeat_weeks: Annotated[
            int, Field(ge=0, le=52, description="Repeat weekly this many times in total (0 = once).")
        ] = 0,
    ) -> dict[str, Any]:
        """Create a calendar event; by default a personal event only you can see."""
        event = {
            "name": name,
            "description": description,
            "format": TEXT_FORMATS[description_format],
            "eventtype": event_type,
            "courseid": course_id,
            "groupid": group_id,
            "timestart": to_timestamp(start),
            "timeduration": duration_minutes * 60,
            "repeats": repeat_weeks,
        }
        raw = await client.call("core_calendar_create_calendar_events", {"events": [event]})
        raise_on_warnings("core_calendar_create_calendar_events", raw)
        return {"created": [event_summary(e, include_description=False) for e in raw.get("events", [])]}

    @reg.write(title="Delete calendar event", functions=["core_calendar_delete_calendar_events"], destructive=True)
    async def delete_calendar_event(
        event_id: EventId,
        whole_series: Annotated[bool, Field(description="Also delete every event in its repeat series.")] = False,
    ) -> dict[str, Any]:
        """Delete a calendar event you are allowed to delete (normally your own personal events)."""
        await client.call(
            "core_calendar_delete_calendar_events", {"events": [{"eventid": event_id, "repeat": whole_series}]}
        )
        return {"deleted": event_id, "whole_series": whole_series}
