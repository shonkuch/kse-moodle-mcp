"""File downloads from the Moodle site."""

import asyncio
from pathlib import Path
from typing import Annotated, Any

from pydantic import Field

from moodle_mcp.client import MoodleClient
from moodle_mcp.errors import MoodleError
from moodle_mcp.registry import Registrar

INLINE_LIMIT = 200_000
TEXT_TYPES = ("text/", "application/json", "application/xml", "application/javascript", "application/x-ipynb+json")


def _is_text(content_type: str) -> bool:
    return content_type.startswith(TEXT_TYPES) or content_type.endswith(("+json", "+xml"))


def _safe_name(name: str) -> str:
    cleaned = "".join("_" if ch in '<>:"/\\|?*' or ord(ch) < 32 else ch for ch in name).strip(". ")
    return cleaned or "download"


def _save(folder: Path, filename: str, content: bytes, overwrite: bool) -> str:
    folder = folder.expanduser()
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / _safe_name(filename)
    if target.exists() and not overwrite:
        raise MoodleError(f"{target} already exists; pass overwrite=true or another save_dir")
    target.write_bytes(content)
    return str(target.resolve())


def register(reg: Registrar, client: MoodleClient) -> None:
    settings = client.settings

    @reg.read(title="Download file", functions=[])
    async def download_file(
        file_url: Annotated[
            str, Field(description="A Moodle file URL (`url` of a file entry, …/pluginfile.php/…) from another tool.")
        ],
        save_dir: Annotated[
            str | None,
            Field(
                description="Folder on this machine to save into. Default: small text inline, else MOODLE_DOWNLOAD_DIR."
            ),
        ] = None,
        overwrite: Annotated[bool, Field(description="Replace a file of the same name in save_dir.")] = False,
    ) -> dict[str, Any]:
        """Fetch a course or submission file. Small text files come back inline; others are saved to disk.

        Only URLs on the configured Moodle site are accepted. This changes nothing in Moodle.
        """
        downloaded = await client.download(file_url, max_bytes=settings.max_download_bytes)
        meta = {"filename": downloaded.filename, "mimetype": downloaded.content_type, "size": len(downloaded.content)}
        if save_dir is None and _is_text(downloaded.content_type) and len(downloaded.content) <= INLINE_LIMIT:
            return meta | {"text": downloaded.content.decode("utf-8", "replace")}
        folder = Path(save_dir) if save_dir else settings.download_dir
        saved = await asyncio.to_thread(_save, folder, downloaded.filename, downloaded.content, overwrite)
        return meta | {"saved_to": saved}
