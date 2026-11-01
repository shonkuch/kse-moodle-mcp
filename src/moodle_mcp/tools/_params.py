"""Shared, documented parameter types for tool signatures."""

from typing import Annotated, Literal

from pydantic import Field

CourseId = Annotated[int, Field(gt=0, description="Course id (`id` from list_my_courses / search_courses).")]
CourseModuleId = Annotated[
    int, Field(gt=0, description="Course module id (`cmid`), as shown in get_course_contents and list_assignments.")
]
AssignId = Annotated[int, Field(gt=0, description="Assignment instance id (`id` from list_assignments; not the cmid).")]
UserId = Annotated[int, Field(gt=0, description="Moodle user id.")]
UserIds = Annotated[list[int], Field(min_length=1, description="Moodle user ids.")]
OptionalUserId = Annotated[int | None, Field(gt=0, description="Moodle user id; omit for the logged-in user.")]
TextFormat = Annotated[Literal["html", "plain", "markdown"], Field(description="Format of the text you pass.")]
