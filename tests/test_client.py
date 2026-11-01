"""MoodleClient against the fake Moodle: login, retries, errors, file URL safety."""

import httpx
import pytest

from moodle_mcp.client import MoodleClient
from moodle_mcp.errors import MoodleAuthError, MoodleError
from tests.conftest import BASE, PASSWORD, FakeMoodle, make_settings

pytestmark = pytest.mark.anyio


def client_for(moodle: FakeMoodle, **overrides: object) -> MoodleClient:
    return MoodleClient(make_settings(**overrides), transport=httpx.MockTransport(moodle.handle))


async def test_logs_in_once_and_encodes_params(moodle: FakeMoodle) -> None:
    moodle.on("core_course_get_contents", [])
    client = client_for(moodle)
    await client.call("core_course_get_contents", {"courseid": 7, "options": [{"name": "x", "value": True}]})
    await client.call("core_course_get_contents", {"courseid": 8})
    assert moodle.logins == 1
    assert moodle.calls_to("core_course_get_contents")[0] == {
        "courseid": "7",
        "options[0][name]": "x",
        "options[0][value]": "1",
    }


async def test_sends_custom_user_agent(moodle: FakeMoodle) -> None:
    await client_for(moodle).site_info()
    assert all(r.headers["user-agent"].startswith("moodle-mcp/") for r in moodle.requests)


async def test_password_goes_in_post_body_only(moodle: FakeMoodle) -> None:
    await client_for(moodle).site_info()
    login = moodle.requests[0]
    assert login.method == "POST"
    assert PASSWORD not in str(login.url)
    assert PASSWORD in login.content.decode()


async def test_relogs_in_when_token_expires(moodle: FakeMoodle) -> None:
    client = client_for(moodle)
    await client.site_info()
    moodle.expire_tokens()
    info = await client.site_info(refresh=True)
    assert info["userid"] == moodle.user_id
    assert moodle.logins == 2


async def test_login_failure_has_hint_and_no_password(moodle: FakeMoodle) -> None:
    client = client_for(moodle, password="wrong-password")
    with pytest.raises(MoodleAuthError) as caught:
        await client.site_info()
    message = str(caught.value)
    assert "invalidlogin" in message
    assert "SSO" in message
    assert "wrong-password" not in message


async def test_moodle_exception_becomes_moodle_error(moodle: FakeMoodle) -> None:
    moodle.on(
        "mod_assign_get_grades",
        {"exception": "required_capability_exception", "errorcode": "nopermissions", "message": "No permission"},
    )
    with pytest.raises(MoodleError, match=r"mod_assign_get_grades: No permission \[nopermissions\]"):
        await client_for(moodle).call("mod_assign_get_grades", {"assignmentids": [1]})


async def test_null_result_is_none(moodle: FakeMoodle) -> None:
    moodle.on("mod_assign_save_grade", None)
    assert await client_for(moodle).call("mod_assign_save_grade") is None


async def test_network_error_message_has_no_url() -> None:
    def explode(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("boom", request=request)

    client = MoodleClient(make_settings(), transport=httpx.MockTransport(explode))
    with pytest.raises(MoodleError, match="network error") as caught:
        await client.site_info()
    assert BASE not in str(caught.value)


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        (f"{BASE}/webservice/pluginfile.php/12/mod_resource/content/0/a.pdf", "/webservice/pluginfile.php/12/"),
        (f"{BASE}/pluginfile.php/12/mod_resource/content/0/a.pdf", "/webservice/pluginfile.php/12/"),
    ],
)
def test_resolve_file_url_rewrites_to_webservice(moodle: FakeMoodle, url: str, expected: str) -> None:
    assert expected in client_for(moodle).resolve_file_url(url)


@pytest.mark.parametrize(
    "url",
    [
        "https://evil.test/webservice/pluginfile.php/1/a.pdf",
        "http://moodle.test/webservice/pluginfile.php/1/a.pdf",
        f"{BASE}/course/view.php?id=3",
    ],
)
def test_resolve_file_url_refuses_other_targets(moodle: FakeMoodle, url: str) -> None:
    with pytest.raises(MoodleError):
        client_for(moodle).resolve_file_url(url)


def test_resolve_file_url_drops_embedded_token(moodle: FakeMoodle) -> None:
    resolved = client_for(moodle).resolve_file_url(
        f"{BASE}/webservice/pluginfile.php/1/a.txt?token=old&forcedownload=1"
    )
    assert "token=" not in resolved
    assert resolved.endswith("?forcedownload=1")


async def test_download_sends_token_in_body_not_url(moodle: FakeMoodle) -> None:
    moodle.files["/webservice/pluginfile.php/1/a.txt"] = ("text/plain", b"hi")
    client = client_for(moodle)
    downloaded = await client.download(f"{BASE}/pluginfile.php/1/a.txt", max_bytes=100)
    assert downloaded.content == b"hi"
    request = moodle.requests[-1]
    assert "token" not in str(request.url)
    assert request.content.decode().startswith("token=token-")


async def test_download_enforces_size_limit(moodle: FakeMoodle) -> None:
    moodle.files["/webservice/pluginfile.php/1/big.bin"] = ("application/octet-stream", b"x" * 101)
    with pytest.raises(MoodleError, match="limit"):
        await client_for(moodle).download(f"{BASE}/webservice/pluginfile.php/1/big.bin", max_bytes=100)
