"""Command line entry point: ``moodle-mcp`` (or ``python -m moodle_mcp``)."""

import argparse
import asyncio
import logging
import sys
from pathlib import Path

from pydantic import ValidationError

from moodle_mcp import __version__
from moodle_mcp.config import Settings
from moodle_mcp.errors import MoodleError
from moodle_mcp.server import create_app


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="moodle-mcp", description="MCP server for Moodle (stdio transport).")
    parser.add_argument("--env-file", type=Path, help="Read settings from this .env file (default: ./.env).")
    parser.add_argument(
        "--read-only", action="store_true", help="Disable all write tools (same as MOODLE_READ_ONLY=true)."
    )
    parser.add_argument("--check", action="store_true", help="Log in, print the site and user, then exit.")
    parser.add_argument("--log-level", default="WARNING", choices=["DEBUG", "INFO", "WARNING", "ERROR"])
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser.parse_args(argv)


def _load_settings(args: argparse.Namespace) -> Settings:
    if args.env_file is not None and not args.env_file.is_file():
        sys.exit(f"moodle-mcp: env file not found: {args.env_file}")
    settings = Settings(_env_file=args.env_file) if args.env_file else Settings()
    return settings.model_copy(update={"read_only": True}) if args.read_only else settings


async def _check(settings: Settings) -> int:
    app = create_app(settings)
    try:
        info = await app.client.site_info()
    except MoodleError as error:
        print(f"FAILED: {error}", file=sys.stderr)
        return 1
    finally:
        await app.client.aclose()
    writes = sum(t.kind == "write" for t in app.tools)
    print(f"OK: {info.get('sitename')} ({info.get('release')})")
    print(f"    user {info.get('username')} (id {info.get('userid')}), service {settings.service}")
    print(f"    {len(info.get('functions', []))} web service functions available")
    mode = ", read-only mode" if settings.read_only else ""
    print(f"    {len(app.tools)} tools registered ({writes} write tools{mode})")
    return 0


def main(argv: list[str] | None = None) -> None:
    args = _parse_args(argv)
    # stdout carries the MCP protocol: logs go to stderr. httpx logs every request at INFO,
    # which is noise in an MCP client's log, so keep it at WARNING.
    logging.basicConfig(level=args.log_level, stream=sys.stderr, format="%(levelname)s %(name)s: %(message)s")
    for noisy in ("httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    try:
        settings = _load_settings(args)
    except ValidationError as error:
        problems = "; ".join(
            (f"MOODLE_{'_'.join(map(str, e['loc'])).upper()}: " if e["loc"] else "") + e["msg"] for e in error.errors()
        )
        sys.exit(f"moodle-mcp: invalid configuration: {problems}")

    if args.check:
        sys.exit(asyncio.run(_check(settings)))
    create_app(settings).mcp.run("stdio")


if __name__ == "__main__":
    main()
