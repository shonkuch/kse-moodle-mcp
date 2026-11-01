"""Pure helpers: parameter encoding, read/write policy, formatting, settings."""

from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from moodle_mcp.client import encode_params
from moodle_mcp.formatting import compact, html_to_text, iso, to_timestamp, truncate
from moodle_mcp.policy import is_read_function
from tests.conftest import PASSWORD, make_settings


def test_encode_params_flattens_nested_structures() -> None:
    pairs = encode_params(
        {
            "courseids": [3, 4],
            "options": [{"name": "excludecontents", "value": True}],
            "plugindata": {"onlinetext_editor": {"text": "hi", "format": 1}},
            "skip": None,
            "flag": False,
        }
    )
    assert pairs == [
        ("courseids[0]", "3"),
        ("courseids[1]", "4"),
        ("options[0][name]", "excludecontents"),
        ("options[0][value]", "1"),
        ("plugindata[onlinetext_editor][text]", "hi"),
        ("plugindata[onlinetext_editor][format]", "1"),
        ("flag", "0"),
    ]


@pytest.mark.parametrize(
    ("function", "is_read"),
    [
        ("core_course_get_contents", True),
        ("mod_forum_get_forum_discussions", True),
        ("core_course_search_courses", True),
        ("core_grades_grader_gradingpanel_point_fetch", True),
        ("core_grades_grader_gradingpanel_point_store", False),
        ("mod_assign_save_grade", False),
        ("mod_assign_submit_for_grading", False),
        ("core_calendar_delete_calendar_events", False),
        ("core_course_view_course", False),
        ("mod_assign_lock_submissions", False),
        ("core_completion_update_activity_completion_status_manually", False),
        ("tool_mobile_call_external_functions", False),
    ],
)
def test_policy_is_conservative(function: str, is_read: bool) -> None:
    assert is_read_function(function) is is_read


def test_html_to_text_keeps_structure_and_links() -> None:
    text = html_to_text(
        '<p>Read <a href="https://x.test/a">this</a>&nbsp;now.</p><ul><li>one</li><li>two</li></ul>'
        "<script>alert(1)</script><p>Done &amp; dusted</p>"
    )
    assert text == "Read this (https://x.test/a) now.\n\n- one\n\n- two\n\nDone & dusted"


def test_truncate_marks_cut_text() -> None:
    assert truncate("abcdef", 3) == "abc… [truncated, 3 more characters]"
    assert truncate("abc", None) == "abc"


def test_time_conversion_round_trips() -> None:
    moment = datetime(2026, 11, 1, 12, 30, tzinfo=timezone(timedelta(hours=2)))
    stamp = to_timestamp(moment)
    assert datetime.fromisoformat(iso(stamp) or "") == moment
    assert iso(0) is None


def test_compact_drops_empty_values_but_keeps_falsy_scalars() -> None:
    assert compact({"a": None, "b": "", "c": [], "d": {}, "e": 0, "f": False}) == {"e": 0, "f": False}


def test_settings_normalize_url_and_hide_password() -> None:
    settings = make_settings(url=" https://moodle.test/ ")
    assert settings.url == "https://moodle.test"
    assert PASSWORD not in repr(settings)


def test_settings_refuse_plain_http_unless_allowed() -> None:
    with pytest.raises(ValidationError, match="plain http"):
        make_settings(url="http://moodle.test")
    assert make_settings(url="http://moodle.test", allow_http=True).url == "http://moodle.test"
