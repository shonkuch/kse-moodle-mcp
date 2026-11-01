"""Errors raised by the Moodle client.

They subclass the MCP ``ToolError`` so that, when one escapes a tool, the model sees the
message instead of a generic "Error executing tool". Messages never contain the token or
the password.
"""

from mcp.server.mcpserver.exceptions import ToolError

# Hints for login error codes returned by /login/token.php.
LOGIN_HINTS: dict[str, str] = {
    "invalidlogin": "Wrong username/password, or the account signs in only through SSO (no Moodle password).",
    "enablewsdisabled": "Web services are disabled on this site.",
    "servicenotavailable": "The configured MOODLE_SERVICE is not enabled on this site.",
    "usernotallowed": "This user is not allowed to use the configured web service.",
    "sitemaintenance": "The site is in maintenance mode.",
    "restoredaccountresetpassword": "The account needs a password reset in the browser first.",
}


class MoodleError(ToolError):
    """Moodle answered with an exception, a warning, or an unusable response."""

    def __init__(self, message: str, *, errorcode: str | None = None, function: str | None = None) -> None:
        self.errorcode = errorcode
        self.function = function
        prefix = f"{function}: " if function else ""
        code = f" [{errorcode}]" if errorcode else ""
        super().__init__(f"{prefix}{message}{code}")


class MoodleAuthError(MoodleError):
    """Password login (token request) failed."""

    def __init__(self, message: str, *, errorcode: str | None = None) -> None:
        hint = LOGIN_HINTS.get(errorcode or "")
        super().__init__(f"Moodle login failed: {message}" + (f". {hint}" if hint else ""), errorcode=errorcode)


class WriteBlockedError(ToolError):
    """A write was attempted while MOODLE_READ_ONLY is on."""
