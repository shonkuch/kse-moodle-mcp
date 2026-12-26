"""Site info and the generic escape hatch for functions without a dedicated tool."""

from typing import Annotated, Any

from pydantic import Field

from moodle_mcp.client import MoodleClient
from moodle_mcp.errors import MoodleError, WriteBlockedError
from moodle_mcp.policy import is_read_function
from moodle_mcp.registry import Registrar

# Result fields that hold credentials (compared in lower case). The model never needs their values.
SECRET_KEYS = frozenset({"userprivateaccesskey", "privatetoken", "token"})
REDACTED = "[redacted]"


def redact_secrets(value: Any) -> Any:
    """Copy a decoded JSON value, replacing the values of credential fields."""
    if isinstance(value, dict):
        return {k: REDACTED if v and str(k).lower() in SECRET_KEYS else redact_secrets(v) for k, v in value.items()}
    if isinstance(value, list):
        return [redact_secrets(item) for item in value]
    return value


def register(reg: Registrar, client: MoodleClient) -> None:
    settings = client.settings

    @reg.read(title="Site and user info", functions=["core_webservice_get_site_info"])
    async def moodle_site_info() -> dict[str, Any]:
        """Show the Moodle site, its version, the logged-in user and this server's mode.

        Call this first to learn your own user id, or to check that login works.
        """
        info = await client.site_info(refresh=True)
        return {
            "site": {"name": info.get("sitename"), "url": info.get("siteurl"), "release": info.get("release")},
            "user": {
                "id": info.get("userid"),
                "username": info.get("username"),
                "fullname": info.get("fullname"),
                "lang": info.get("lang"),
                "is_site_admin": info.get("userissiteadmin"),
            },
            "limits": {
                "max_upload_bytes": info.get("usermaxuploadfilesize"),
                "quota_bytes": info.get("userquota"),
                "can_upload": bool(info.get("uploadfiles")),
                "can_download": bool(info.get("downloadfiles")),
            },
            "service": settings.service,
            "function_count": len(info.get("functions", [])),
            "read_only": settings.read_only,
        }

    @reg.generic(title="List web service functions", read_only_hint=True)
    async def moodle_list_functions(
        contains: Annotated[
            str | None, Field(description="Only names containing this text, e.g. 'forum' or 'mod_quiz'.")
        ] = None,
    ) -> dict[str, Any]:
        """List the Moodle web service functions this login may call, for use with moodle_call.

        Each entry says whether it is treated as a read or a write; writes are refused by
        moodle_call while the server runs read-only.
        """
        names = sorted(await client.available_functions())
        if contains:
            needle = contains.lower()
            names = [n for n in names if needle in n.lower()]
        return {
            "count": len(names),
            "read_only_mode": settings.read_only,
            "functions": [{"name": n, "kind": "read" if is_read_function(n) else "write"} for n in names],
        }

    @reg.generic(title="Call any web service function", read_only_hint=False)
    async def moodle_call(
        function: Annotated[
            str, Field(min_length=3, description="Function name, e.g. 'mod_forum_get_forum_discussions'.")
        ],
        params: Annotated[
            dict[str, Any] | None,
            Field(
                description=(
                    "Function arguments as JSON. Nest lists and objects naturally, e.g. "
                    '{"courseids": [12], "options": [{"name": "x", "value": 1}]}; they are encoded '
                    "the way Moodle's REST protocol expects."
                ),
            ),
        ] = None,
    ) -> dict[str, Any]:
        """Call any Moodle web service function available to this login and return its raw result.

        Use it only when no dedicated tool fits. Check the name and kind with
        moodle_list_functions first. The function's parameters are documented at
        <site>/admin/webservice/documentation.php and in Moodle's developer docs.
        Treat it as able to change data: it may run writes unless the server is read-only.
        Access keys and tokens in the result are replaced with "[redacted]".
        """
        if function not in await client.available_functions():
            raise MoodleError("not available to this login (see moodle_list_functions)", function=function)
        if settings.read_only and not is_read_function(function):
            raise WriteBlockedError(f"{function} looks like a write and the server is read-only (MOODLE_READ_ONLY)")
        return {"function": function, "result": redact_secrets(await client.call(function, params or {}))}
