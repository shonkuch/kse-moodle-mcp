"""Read/write classification of Moodle web service function names.

Used by ``moodle_call`` when MOODLE_READ_ONLY is on. It is deliberately conservative:
a function counts as a read only if its name contains a read verb and no write verb.
Anything else (including ``*_view_*`` functions, which log events) is treated as a write.
"""

import re

WRITE_VERBS = frozenset(
    "add agree approve assign cancel complete copy create decline delete duplicate edit enrol import lock mark "
    "move post process remove reset revert save send set start store submit toggle unassign unenrol unlock "
    "update upload view".split()
)
READ_VERBS = frozenset("get search list fetch check can is export info".split())


def _words(function: str) -> set[str]:
    return set(re.split(r"[_\W]+", function.lower()))


def is_read_function(function: str) -> bool:
    words = _words(function)
    return bool(words & READ_VERBS) and not (words & WRITE_VERBS)
