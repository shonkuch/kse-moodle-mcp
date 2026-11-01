"""Helpers that turn raw Moodle payloads into compact, model-friendly values."""

import html
import re
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from html.parser import HTMLParser
from typing import Any

DEFAULT_TEXT_LIMIT = 4000

# Moodle text formats (FORMAT_* constants).
TEXT_FORMATS: dict[str, int] = {"moodle": 0, "html": 1, "plain": 2, "markdown": 4}


def iso(timestamp: int | float | None) -> str | None:
    """Unix timestamp -> ISO 8601 in the server machine's local time zone; 0/None -> None."""
    if not timestamp:
        return None
    return datetime.fromtimestamp(timestamp, UTC).astimezone().isoformat(timespec="seconds")


def to_timestamp(value: datetime) -> int:
    """Datetime -> Unix timestamp; a naive datetime is taken as local time."""
    if value.tzinfo is None:
        value = value.astimezone()
    return int(value.timestamp())


class _TextExtractor(HTMLParser):
    _BLOCK = frozenset({"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "pre", "blockquote", "table"})
    _SKIP = frozenset({"script", "style"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._href: str | None = None
        self._skipping = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self._SKIP:
            self._skipping += 1
        elif tag in self._BLOCK:
            self.parts.append("\n")
        if tag == "li":
            self.parts.append("- ")
        elif tag == "a":
            self._href = dict(attrs).get("href")
        elif tag == "img" and (alt := dict(attrs).get("alt")):
            self.parts.append(f"[image: {alt}]")

    def handle_endtag(self, tag: str) -> None:
        if tag in self._SKIP:
            self._skipping = max(0, self._skipping - 1)
        elif tag in self._BLOCK:
            self.parts.append("\n")
        elif tag == "a" and self._href:
            self.parts.append(f" ({self._href})")
            self._href = None

    def handle_data(self, data: str) -> None:
        if not self._skipping:
            self.parts.append(data)


def html_to_text(value: str | None, limit: int | None = DEFAULT_TEXT_LIMIT) -> str:
    """Strip HTML to readable plain text, keeping line breaks, list bullets and link targets."""
    if not value:
        return ""
    parser = _TextExtractor()
    parser.feed(value)
    parser.close()
    text = html.unescape("".join(parser.parts)).replace("\xa0", " ").replace("\r", "")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return truncate(text, limit)


def truncate(text: str, limit: int | None) -> str:
    if limit is None or len(text) <= limit:
        return text
    return text[:limit].rstrip() + f"… [truncated, {len(text) - limit} more characters]"


def file_entry(raw: Mapping[str, Any]) -> dict[str, Any]:
    """A Moodle file record -> the fields a model needs (pass ``fileurl`` to download_file)."""
    return compact(
        {
            "filename": raw.get("filename"),
            "filepath": raw.get("filepath") if raw.get("filepath") not in (None, "/") else None,
            "size": raw.get("filesize"),
            "mimetype": raw.get("mimetype"),
            "url": raw.get("fileurl"),
            "modified": iso(raw.get("timemodified")),
        }
    )


def files(raws: Iterable[Mapping[str, Any]] | None) -> list[dict[str, Any]]:
    return [file_entry(f) for f in raws or [] if f.get("filename") not in (None, ".")]


def compact(data: dict[str, Any]) -> dict[str, Any]:
    """Drop keys whose value is None, an empty string or an empty list/dict (keeps 0 and False)."""
    return {k: v for k, v in data.items() if v is not None and v != "" and v != [] and v != {}}
