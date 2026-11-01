"""Shared fixtures: an in-process fake Moodle behind ``httpx.MockTransport``."""

import json
import re
from collections.abc import AsyncIterator, Callable
from typing import Any
from urllib.parse import parse_qsl

import httpx
import pytest
from mcp import Client

from moodle_mcp.config import Settings
from moodle_mcp.server import App, create_app

BASE = "https://moodle.test"
PASSWORD = "s3cret-pass"

type Handler = Callable[[dict[str, str]], Any]


class FakeMoodle:
    """Answers token, REST, upload and pluginfile requests like a (very small) Moodle."""

    def __init__(self) -> None:
        self.handlers: dict[str, Handler] = {}
        self.calls: list[tuple[str, dict[str, str]]] = []
        self.requests: list[httpx.Request] = []
        self.logins = 0
        self.valid_tokens: set[str] = set()
        self.uploads: list[dict[str, Any]] = []
        self.files: dict[str, tuple[str, bytes]] = {}
        self.user_id = 5
        self.on("core_webservice_get_site_info", self._site_info)

    def on(self, function: str, handler: Handler | Any) -> None:
        self.handlers[function] = handler if callable(handler) else (lambda _p, value=handler: value)

    def calls_to(self, function: str) -> list[dict[str, str]]:
        return [params for name, params in self.calls if name == function]

    def expire_tokens(self) -> None:
        self.valid_tokens.clear()

    def _site_info(self, _params: dict[str, str]) -> dict[str, Any]:
        return {
            "sitename": "Test Moodle",
            "siteurl": BASE,
            "release": "4.2.1+",
            "username": "student1",
            "fullname": "Student One",
            "userid": self.user_id,
            "lang": "en",
            "userprivateaccesskey": "must-not-leak",
            "functions": [{"name": name, "version": "1"} for name in self.handlers],
        }

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if path == "/login/token.php":
            form = dict(parse_qsl(request.content.decode()))
            if form.get("password") != PASSWORD:
                return httpx.Response(200, json={"error": "Invalid login", "errorcode": "invalidlogin"})
            self.logins += 1
            token = f"token-{self.logins}"
            self.valid_tokens.add(token)
            return httpx.Response(200, json={"token": token, "privatetoken": None})
        if path == "/webservice/rest/server.php":
            form = dict(parse_qsl(request.content.decode(), keep_blank_values=True))
            if form.pop("wstoken", None) not in self.valid_tokens:
                return httpx.Response(
                    200, json={"exception": "moodle_exception", "errorcode": "invalidtoken", "message": "Invalid token"}
                )
            function = form.pop("wsfunction")
            form.pop("moodlewsrestformat")
            self.calls.append((function, form))
            handler = self.handlers.get(function)
            if handler is None:
                return httpx.Response(
                    200,
                    json={
                        "exception": "webservice_access_exception",
                        "errorcode": "accessexception",
                        "message": "Access control exception",
                    },
                )
            result = handler(form)
            return httpx.Response(200, content=json.dumps(result).encode())
        if path == "/webservice/upload.php":
            body = request.content.decode("latin-1")
            fields = dict(re.findall(r'name="(\w+)"\r\n\r\n([^\r]*)\r\n', body))
            filename = re.search(r'filename="([^"]+)"', body)
            if fields.get("token") not in self.valid_tokens:
                return httpx.Response(200, json={"error": "Invalid token", "errorcode": "invalidtoken"})
            item_id = int(fields.get("itemid") or 0) or 900 + len(self.uploads)
            self.uploads.append(
                {"itemid": item_id, "filename": filename and filename.group(1), "filepath": fields.get("filepath")}
            )
            return httpx.Response(200, json=[{"itemid": item_id, "filename": filename and filename.group(1)}])
        if path.startswith("/webservice/pluginfile.php"):
            if dict(parse_qsl(request.content.decode())).get("token") not in self.valid_tokens:
                return httpx.Response(200, json={"error": "Invalid token", "errorcode": "invalidtoken"})
            content_type, content = self.files[path]
            return httpx.Response(200, content=content, headers={"content-type": content_type})
        return httpx.Response(404)


def make_settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {"url": BASE, "username": "student1", "password": PASSWORD} | overrides
    return Settings(_env_file=None, **values)


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch: pytest.MonkeyPatch) -> None:
    import os

    for key in list(os.environ):
        if key.startswith("MOODLE_"):
            monkeypatch.delenv(key)


@pytest.fixture
def moodle() -> FakeMoodle:
    return FakeMoodle()


@pytest.fixture
def make_app(moodle: FakeMoodle) -> Callable[..., App]:
    def factory(**overrides: Any) -> App:
        return create_app(make_settings(**overrides), transport=httpx.MockTransport(moodle.handle))

    return factory


@pytest.fixture
async def mcp_client(make_app: Callable[..., App]) -> AsyncIterator[Client]:
    async with Client(make_app().mcp, raise_exceptions=True) as client:
        yield client
