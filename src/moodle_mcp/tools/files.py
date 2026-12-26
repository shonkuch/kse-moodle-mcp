"""File downloads from the Moodle site."""

import asyncio
import os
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


def _resolve_folder(root: Path, save_dir: str | None) -> Path:
    """Return the folder to save into, refusing anything outside the download folder ``root``.

    Downloads are allowed in read-only mode, so the model must not be able to pick any path on disk.
    """
    # Compare the paths as text first (abspath, unlike resolve, does not touch the disk), so a refused
    # path such as a network share is never accessed. Then compare again with symlinks resolved.
    root = Path(os.path.abspath(root.expanduser()))  # noqa: PTH100
    folder = Path(os.path.abspath(root / Path(save_dir or "").expanduser()))  # noqa: PTH100
    if not folder.is_relative_to(root) or not folder.resolve().is_relative_to(root.resolve()):
        raise MoodleError(f"save_dir must be inside the download folder {root} (set by MOODLE_DOWNLOAD_DIR)")
    return folder


def _save(folder: Path, filename: str, content: bytes, overwrite: bool) -> str:
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / _safe_name(filename)
    if target.is_symlink():
        raise MoodleError(f"{target} is a symbolic link; refusing to write through it")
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
                description=(
                    "Subfolder of the download folder (MOODLE_DOWNLOAD_DIR) to save into; paths outside it are "
                    "refused. Default: small text inline, else the download folder itself."
                )
            ),
        ] = None,
        overwrite: Annotated[bool, Field(description="Replace a file of the same name in save_dir.")] = False,
    ) -> dict[str, Any]:
        """Fetch a course or submission file. Small text files come back inline; others are saved to disk.

        Only URLs on the configured Moodle site are accepted, and files are only saved inside the
        download folder. This changes nothing in Moodle.
        """
        folder = await asyncio.to_thread(_resolve_folder, settings.download_dir, save_dir)
        downloaded = await client.download(file_url, max_bytes=settings.max_download_bytes)
        meta = {"filename": downloaded.filename, "mimetype": downloaded.content_type, "size": len(downloaded.content)}
        if save_dir is None and _is_text(downloaded.content_type) and len(downloaded.content) <= INLINE_LIMIT:
            return meta | {"text": downloaded.content.decode("utf-8", "replace")}
        saved = await asyncio.to_thread(_save, folder, downloaded.filename, downloaded.content, overwrite)
        return meta | {"saved_to": saved}
