"""Tool groups. Each module exposes ``register(registrar, client)``."""

from collections.abc import Callable
from types import ModuleType

from moodle_mcp.client import MoodleClient
from moodle_mcp.registry import Registrar
from moodle_mcp.tools import assignments, calendar, completion, courses, files, grades, grading, site

# Order is the order tools are listed in, and documented in docs/tools.md.
GROUPS: tuple[tuple[str, ModuleType], ...] = (
    ("Site and escape hatch", site),
    ("Courses and people", courses),
    ("Assignments (student)", assignments),
    ("Assignment grading (teacher)", grading),
    ("Grades", grades),
    ("Calendar", calendar),
    ("Completion", completion),
    ("Files", files),
)


def register_all(registrar: Registrar, client: MoodleClient) -> None:
    for group, module in GROUPS:
        register: Callable[[Registrar, MoodleClient], None] = module.register
        register(registrar.for_group(group), client)
