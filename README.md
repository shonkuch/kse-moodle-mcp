# Moodle MCP

An [MCP](https://modelcontextprotocol.io) server that lets an AI assistant (Claude Desktop, Claude
Code, any MCP client) read and write a Moodle site through Moodle's REST web services, signed in
with your own Moodle **username and password**.

Built and tested against Kyiv School of Economics' Moodle (`teaching.kse.org.ua`, Moodle 4.2.1+,
`moodle_mobile_app` service). It should work with other Moodle 4.x sites that have mobile web
services enabled, but those are untested.

This is an unofficial project, not affiliated with or endorsed by Kyiv School of Economics or Moodle.

- **32 tools**: courses and contents, assignments (submit as a student, grade as a teacher), grades,
  calendar, completion, file downloads, plus a generic `moodle_call` for the other ~400 functions.
- **Password login**: the server swaps your credentials for a web service token, keeps it in
  memory only, and logs in again when it expires. The password never passes through the model.
- **Safe writes**: write tools carry MCP annotations (`destructiveHint`, `idempotentHint`) so
  clients ask before running them; `MOODLE_READ_ONLY=true` removes every write tool.
- Python 3.13, [uv](https://docs.astral.sh/uv/), official MCP Python SDK 2.x, async `httpx`, stdio transport.

## Quick start

You need [git](https://git-scm.com/downloads) and
[uv](https://docs.astral.sh/uv/getting-started/installation/) 0.9 or newer. uv installs Python 3.13
itself if you don't have it.

```bash
git clone https://github.com/shonkuch/kse-moodle-mcp.git
```

```bash
cd kse-moodle-mcp
```

```bash
uv sync
```

```bash
cp .env.example .env
```

Edit `.env` and set `MOODLE_URL`, `MOODLE_USERNAME`, `MOODLE_PASSWORD`, then check the login:

```bash
uv run moodle-mcp --check
```

```
OK: Kyiv School of Economics (4.2.1+ (Build: 20230728))
    user XXXXX (id XXXXX), service moodle_mobile_app
    412 web service functions available
    32 tools registered (9 write tools)
```

## Connect a client

The server speaks MCP over stdio. `uv run --directory <project>` makes it find `.env` in the
project folder whatever the client's working directory is.

**Let an agent do it**: open this repository in Claude Code (or another coding agent) and say:

> Install this as an MCP server following docs/agent-install.md

[docs/agent-install.md](docs/agent-install.md) walks an agent through dependencies, the `.env`
(which you fill in yourself, so the password never goes through the chat), a login check,
registering with Claude Code or Claude Desktop, and troubleshooting.

**By hand**, with `<REPO>` being the absolute path of this repository:

```bash
claude mcp add --transport stdio --scope user moodle -- uv run --directory <REPO> moodle-mcp
```

For Claude Desktop, add a `moodle` entry with command `uv` and args
`["run", "--directory", "<REPO>", "moodle-mcp"]` under `mcpServers` in
`claude_desktop_config.json`, then restart the app. Add `--read-only` after `moodle-mcp` to
expose read tools only.

## Configuration

Settings come from environment variables or `.env` (`--env-file PATH` to use another file).

| Variable | Default | Meaning |
|---|---|---|
| `MOODLE_URL` | (required) | Site base URL, e.g. `https://teaching.kse.org.ua` |
| `MOODLE_USERNAME` | (required) | Moodle username |
| `MOODLE_PASSWORD` | (required) | Moodle password (an account with a Moodle password, not SSO-only) |
| `MOODLE_SERVICE` | `moodle_mobile_app` | Web service shortname the token is issued for |
| `MOODLE_READ_ONLY` | `false` | Hide write tools; `moodle_call` refuses write-like functions |
| `MOODLE_TIMEOUT` | `30` | HTTP timeout in seconds |
| `MOODLE_VERIFY_TLS` | `true` | Verify the site's TLS certificate |
| `MOODLE_ALLOW_HTTP` | `false` | Permit a plain `http://` URL (sends the password unencrypted) |
| `MOODLE_DOWNLOAD_DIR` | `~/Downloads/moodle-mcp` | Folder `download_file` saves into; it cannot write anywhere else |
| `MOODLE_MAX_DOWNLOAD_MB` | `50` | Largest file `download_file` (and re-uploads) will fetch |
| `MOODLE_USER_AGENT` | `moodle-mcp/<version>` | Sent on every request; KSE's site rejects Python's default |

Command line: `moodle-mcp [--env-file PATH] [--read-only] [--check] [--log-level LEVEL]`.
Logs go to stderr (stdout carries the protocol).

## Tools

Full reference with every parameter: **[docs/tools.md](docs/tools.md)** (generated from the code).

| Area | Read | Write |
|---|---|---|
| Site | `moodle_site_info`, `moodle_list_functions` | `moodle_call` (any function; guarded by read-only) |
| Courses | `list_my_courses`, `search_courses`, `get_course`, `get_course_contents`, `get_course_module`, `list_course_participants`, `get_users` | |
| Assignments (student) | `list_assignments`, `get_submission_status` | `save_submission`, `submit_for_grading` |
| Grading (teacher) | `list_assignment_participants`, `list_submissions`, `list_assignment_grades` | `save_grade`, `set_submissions_locked`, `revert_submissions_to_draft`, `grant_extensions` |
| Grades | `get_course_grades_overview`, `get_grade_items` | |
| Calendar | `get_deadlines`, `get_upcoming_events`, `get_calendar_event` | `create_calendar_event`, `delete_calendar_event` |
| Completion | `get_activities_completion`, `get_course_completion` | `set_activity_completion` |
| Files | `download_file` | |

Outputs are trimmed for the model: HTML becomes plain text, timestamps become ISO 8601 in local
time, and empty fields are dropped. Tools that take times accept ISO 8601.

## Safety and credentials

- Credentials are read from `.env` (git-ignored) or the environment and sent only to
  `MOODLE_URL/login/token.php` in a POST body. The password is a `SecretStr` and never logged.
- The token stays in memory. Downloads send it in the POST body, so it never shows up in a URL or
  a log line. `download_file` only fetches URLs on the configured site, so the token cannot be
  sent elsewhere.
- `download_file` stays available in read-only mode, so it saves only inside `MOODLE_DOWNLOAD_DIR`
  (or its subfolders), and replaces an existing file there only with `overwrite=true`.
- `save_submission` can upload **any local file the server's user can read**: the model names the
  path. Check the file paths before approving that call, or run read-only, which removes the tool.
- `moodle_call` returns raw results, but replaces the values of `token`, `privatetoken` and
  `userprivateaccesskey` fields with `[redacted]`.
- Every tool acts as you, with your Moodle permissions; teacher tools only work in courses where
  you have those rights.
- Write tools are annotated so MCP clients can ask for confirmation. The server's instructions
  also tell the model to confirm before submitting, grading or deleting.
- For an assistant that may only look, run with `--read-only` / `MOODLE_READ_ONLY=true`: write
  tools are not registered and `moodle_call` accepts only read-like functions (see
  [`policy.py`](src/moodle_mcp/policy.py)).

## Limitations

- **SSO-only accounts** (Google login without a Moodle password) cannot use password login.
  `--check` reports `invalidlogin`.
- **Advanced grading** (rubrics, marking guides) and **feedback files** are not covered by
  `save_grade`. Use `moodle_call` with `mod_assign_save_grade` for those.
- **Forums, messages, quizzes** etc. have no dedicated tools; reach them through
  `moodle_list_functions` + `moodle_call`.
- `save_submission` keeps the parts you don't change by sending them back. Images embedded in
  online text are not copied over. Moodle 4.2 has no web service for deleting a submission.

## Development

```bash
uv run pytest
```

```bash
uv run pytest -m live -s
```

```bash
uv run ruff check src tests
```

```bash
uv run mypy
```

```bash
uv run python -m moodle_mcp.docgen
```

- `pytest` runs offline against an in-process fake Moodle. `-m live` runs a **read-only** smoke
  test against the site in `.env` (the server is built read-only, so no write tool exists).
- `docgen` rewrites `docs/tools.md`, and a test fails if it is stale.
- How the code fits together, and how to add a tool: [docs/architecture.md](docs/architecture.md).

## License

[MIT](LICENSE)
