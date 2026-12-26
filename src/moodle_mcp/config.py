"""Runtime settings, read from environment variables (prefix ``MOODLE_``) or a ``.env`` file."""

from pathlib import Path
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from moodle_mcp import __version__


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="MOODLE_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    url: str = Field(description="Base URL of the Moodle site, e.g. https://moodle.example.edu")
    username: str = Field(min_length=1, description="Moodle username used for password login")
    password: SecretStr = Field(description="Moodle password; exchanged for a web service token, never logged")
    service: str = Field(
        default="moodle_mobile_app",
        description="Web service shortname the token is issued for",
    )
    read_only: bool = Field(default=False, description="Hide every write tool and block writes in moodle_call")
    timeout: float = Field(default=30.0, gt=0, description="HTTP timeout in seconds")
    verify_tls: bool = Field(default=True, description="Verify the site's TLS certificate")
    allow_http: bool = Field(default=False, description="Allow a plain http:// site URL (credentials sent in clear)")
    download_dir: Path = Field(
        default_factory=lambda: Path.home() / "Downloads" / "moodle-mcp",
        description="Folder download_file saves into; it cannot write outside it",
    )
    max_download_mb: int = Field(default=50, gt=0, description="Largest file download_file will fetch")
    user_agent: str = Field(
        default=f"moodle-mcp/{__version__}",
        description="User-Agent header; some sites reject the default Python one",
    )

    @field_validator("url")
    @classmethod
    def _normalize_url(cls, value: str) -> str:
        value = value.strip().rstrip("/")
        parts = urlsplit(value)
        if parts.scheme not in ("http", "https") or not parts.netloc:
            raise ValueError("must be an absolute http(s) URL, e.g. https://moodle.example.edu")
        if parts.query or parts.fragment:
            raise ValueError("must not contain a query string or fragment")
        return value

    @model_validator(mode="after")
    def _refuse_plain_http(self) -> "Settings":
        if self.url.startswith("http://") and not self.allow_http:
            raise ValueError("MOODLE_URL uses plain http; set MOODLE_ALLOW_HTTP=true to send credentials unencrypted")
        return self

    @property
    def max_download_bytes(self) -> int:
        return self.max_download_mb * 1024 * 1024
