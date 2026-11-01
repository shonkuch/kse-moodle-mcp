"""Async client for Moodle's REST web services, authenticated by username and password.

The password is exchanged for a token at ``/login/token.php`` on first use. The token
lives in memory only; when Moodle reports it invalid, the client logs in again once
and retries the call.
"""

import asyncio
import json
import logging
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any
from urllib.parse import unquote, urlencode, urlsplit, urlunsplit

import httpx

from moodle_mcp.config import Settings
from moodle_mcp.errors import MoodleAuthError, MoodleError

log = logging.getLogger(__name__)

REST_PATH = "/webservice/rest/server.php"
TOKEN_PATH = "/login/token.php"
UPLOAD_PATH = "/webservice/upload.php"
WS_PLUGINFILE_PATH = "/webservice/pluginfile.php"
PLUGINFILE_PATH = "/pluginfile.php"

# Error codes after which a fresh login is worth one retry.
RELOGIN_ERRORCODES = frozenset({"invalidtoken"})


def encode_params(params: Mapping[str, Any]) -> list[tuple[str, str]]:
    """Flatten nested params into Moodle's REST form encoding.

    ``{"courseids": [3, 4], "options": [{"name": "x", "value": True}]}`` becomes
    ``courseids[0]=3, courseids[1]=4, options[0][name]=x, options[0][value]=1``.
    ``None`` values are dropped; booleans become ``1``/``0``.
    """
    pairs: list[tuple[str, str]] = []

    def walk(key: str, value: Any) -> None:
        match value:
            case None:
                return
            case bool():
                pairs.append((key, "1" if value else "0"))
            case Mapping():
                for sub_key, sub_value in value.items():
                    walk(f"{key}[{sub_key}]", sub_value)
            case list() | tuple():
                for index, item in enumerate(value):
                    walk(f"{key}[{index}]", item)
            case _:
                pairs.append((key, str(value)))

    for key, value in params.items():
        walk(key, value)
    return pairs


@dataclass(frozen=True, slots=True)
class DownloadedFile:
    filename: str
    content_type: str
    content: bytes


class MoodleClient:
    def __init__(self, settings: Settings, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.settings = settings
        self.base_url = settings.url
        self._http = httpx.AsyncClient(
            timeout=settings.timeout,
            verify=settings.verify_tls,
            follow_redirects=False,
            headers={"User-Agent": settings.user_agent, "Accept": "application/json"},
            transport=transport,
        )
        self._token: str | None = None
        self._login_lock = asyncio.Lock()
        self._site_info: dict[str, Any] | None = None

    async def aclose(self) -> None:
        await self._http.aclose()

    # -- authentication -------------------------------------------------------------------

    async def login(self) -> None:
        """Exchange username and password for a web service token."""
        data = {
            "username": self.settings.username,
            "password": self.settings.password.get_secret_value(),
            "service": self.settings.service,
        }
        response = await self._post(TOKEN_PATH, content=urlencode(data))
        if response.is_redirect:
            raise MoodleAuthError(
                "the token endpoint redirected (SSO-only login or an http->https redirect); "
                "credentials were not re-sent"
            )
        payload = _json_or_none(response)
        if not isinstance(payload, dict):
            raise MoodleAuthError(f"unexpected reply from the token endpoint (HTTP {response.status_code})")
        if token := payload.get("token"):
            self._token = str(token)
            log.info("Logged in to %s as %s", self.base_url, self.settings.username)
            return
        raise MoodleAuthError(str(payload.get("error") or "no token returned"), errorcode=payload.get("errorcode"))

    async def _ensure_token(self) -> str:
        async with self._login_lock:
            if self._token is None:
                await self.login()
            assert self._token is not None
            return self._token

    async def _relogin(self, stale_token: str) -> str:
        async with self._login_lock:
            # Another coroutine may have refreshed it already.
            if self._token == stale_token:
                self._token = None
                self._site_info = None
                await self.login()
            assert self._token is not None
            return self._token

    # -- REST calls -----------------------------------------------------------------------

    async def call(self, function: str, params: Mapping[str, Any] | None = None) -> Any:
        """Call a web service function and return its decoded JSON result."""
        token = await self._ensure_token()
        try:
            return await self._call_once(token, function, params or {})
        except MoodleError as error:
            if error.errorcode not in RELOGIN_ERRORCODES:
                raise
            log.info("Token rejected (%s); logging in again", error.errorcode)
            token = await self._relogin(token)
            return await self._call_once(token, function, params or {})

    async def _call_once(self, token: str, function: str, params: Mapping[str, Any]) -> Any:
        pairs = [("wstoken", token), ("wsfunction", function), ("moodlewsrestformat", "json")]
        pairs += encode_params(params)
        response = await self._post(REST_PATH, content=urlencode(pairs), function=function)
        if response.status_code != 200:
            raise MoodleError(f"HTTP {response.status_code}", function=function)
        if not response.content.strip():
            return None
        payload = _json_or_none(response)
        if payload is None and response.text.strip() != "null":
            raise MoodleError("response was not JSON", function=function)
        if isinstance(payload, dict) and "exception" in payload:
            message = str(payload.get("message") or payload["exception"])
            raise MoodleError(message, errorcode=payload.get("errorcode"), function=function)
        return payload

    async def _post(self, path: str, *, content: str, function: str | None = None) -> httpx.Response:
        try:
            return await self._http.post(
                self.base_url + path,
                content=content,
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
        except httpx.HTTPError as error:
            # The request URL never carries secrets, but keep messages generic anyway.
            raise MoodleError(f"network error talking to Moodle: {type(error).__name__}", function=function) from None

    # -- site info ------------------------------------------------------------------------

    async def site_info(self, *, refresh: bool = False) -> dict[str, Any]:
        """``core_webservice_get_site_info``, cached until the next re-login."""
        if self._site_info is None or refresh:
            info = await self.call("core_webservice_get_site_info")
            if not isinstance(info, dict):
                raise MoodleError("unexpected site info", function="core_webservice_get_site_info")
            self._site_info = info
        return self._site_info

    async def user_id(self) -> int:
        return int((await self.site_info())["userid"])

    async def available_functions(self) -> set[str]:
        return {f["name"] for f in (await self.site_info()).get("functions", [])}

    # -- files ----------------------------------------------------------------------------

    async def upload_file(self, filename: str, content: bytes, *, item_id: int = 0, filepath: str = "/") -> int:
        """Upload a file into a draft area and return the draft item id.

        ``item_id=0`` creates a new draft area; pass the returned id again to add more files to it.
        """
        token = await self._ensure_token()
        try:
            response = await self._http.post(
                self.base_url + UPLOAD_PATH,
                data={"token": token, "filearea": "draft", "itemid": str(item_id), "filepath": filepath},
                files={"file_1": (filename, content)},
            )
        except httpx.HTTPError as error:
            raise MoodleError(f"network error uploading {filename!r}: {type(error).__name__}") from None
        payload = _json_or_none(response)
        if isinstance(payload, list) and payload and isinstance(payload[0], dict) and "itemid" in payload[0]:
            return int(payload[0]["itemid"])
        if isinstance(payload, dict):
            message = payload.get("error") or payload.get("message") or "upload failed"
            raise MoodleError(f"uploading {filename!r}: {message}", errorcode=payload.get("errorcode"))
        raise MoodleError(f"uploading {filename!r}: unexpected reply (HTTP {response.status_code})")

    def resolve_file_url(self, file_url: str) -> str:
        """Check that ``file_url`` points at this site's pluginfile and return its web service form.

        Refusing other hosts keeps the token from being sent anywhere but Moodle.
        """
        site, url = urlsplit(self.base_url), urlsplit(file_url.strip())
        if (url.scheme, url.netloc.lower()) != (site.scheme, site.netloc.lower()):
            raise MoodleError(f"refusing to download from outside {self.base_url}")
        relative = url.path.removeprefix(site.path)
        if relative.startswith(PLUGINFILE_PATH):
            relative = WS_PLUGINFILE_PATH + relative.removeprefix(PLUGINFILE_PATH)
        elif not relative.startswith(WS_PLUGINFILE_PATH):
            raise MoodleError("only Moodle file URLs (…/pluginfile.php/…) can be downloaded")
        # Drop any token already in the URL; the current one is sent in the request body.
        query = "&".join(p for p in url.query.split("&") if p and not p.startswith("token="))
        return urlunsplit((site.scheme, site.netloc, site.path + relative, query, ""))

    async def download(self, file_url: str, *, max_bytes: int) -> DownloadedFile:
        url = self.resolve_file_url(file_url)
        token = await self._ensure_token()
        try:
            # The token goes in the POST body (Moodle accepts it there), so it never appears in a URL or log.
            async with self._http.stream(
                "POST",
                url,
                content=urlencode({"token": token}),
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            ) as response:
                if response.status_code != 200:
                    raise MoodleError(f"download failed (HTTP {response.status_code})")
                declared = int(response.headers.get("content-length") or 0)
                if declared > max_bytes:
                    raise MoodleError(f"file is {declared} bytes, over the {max_bytes}-byte limit")
                chunks: list[bytes] = []
                size = 0
                async for chunk in response.aiter_bytes():
                    size += len(chunk)
                    if size > max_bytes:
                        raise MoodleError(f"file exceeds the {max_bytes}-byte limit")
                    chunks.append(chunk)
                content_type = response.headers.get("content-type", "application/octet-stream")
                disposition = response.headers.get("content-disposition", "")
        except httpx.HTTPError as error:
            raise MoodleError(f"network error downloading file: {type(error).__name__}") from None
        content = b"".join(chunks)
        # Moodle answers some failures (e.g. a bad token) with a JSON error body.
        if content_type.startswith("application/json") and b'"errorcode"' in content[:2000]:
            payload = _json_bytes_or_none(content)
            if isinstance(payload, dict) and "errorcode" in payload:
                raise MoodleError(str(payload.get("error") or payload.get("message")), errorcode=payload["errorcode"])
        return DownloadedFile(_filename(url, disposition), content_type.split(";")[0].strip(), content)


def _filename(url: str, disposition: str) -> str:
    if match := re.search(r"filename\*=UTF-8''([^;]+)", disposition, re.IGNORECASE):
        return unquote(match.group(1))
    if match := re.search(r'filename="?([^";]+)"?', disposition, re.IGNORECASE):
        return match.group(1)
    return unquote(PurePosixPath(urlsplit(url).path).name) or "download"


def _json_or_none(response: httpx.Response) -> Any:
    return _json_bytes_or_none(response.content)


def _json_bytes_or_none(content: bytes) -> Any:
    try:
        return json.loads(content)
    except ValueError:
        return None


def raise_on_warnings(function: str, result: Any) -> None:
    """Raise if a write returned Moodle warnings (how many functions report failure)."""
    warnings: Sequence[Any] = []
    if isinstance(result, list):
        warnings = result
    elif isinstance(result, dict):
        warnings = result.get("warnings") or []
    if warnings:
        details = "; ".join(
            str(w.get("message") or w.get("warningcode") or w) if isinstance(w, dict) else str(w) for w in warnings
        )
        raise MoodleError(details, function=function)
