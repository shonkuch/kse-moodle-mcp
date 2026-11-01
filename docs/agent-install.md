# Installing the Moodle MCP server (instructions for an AI agent)

You are a coding agent (Claude Code or similar) asked to install this repository as an MCP server
for the user. Follow these steps in order. Each step lists a check; do not move on until it
passes.

**Ground rules**

- **Never ask the user to type their Moodle password into the chat**, and never write it
  yourself. The user puts credentials into `.env` with their own editor. You may read `.env` only
  to check which keys are set (`KEY=<set>`), never to print values.
- Do not commit `.env`; it is git-ignored. Do not change `.gitignore` to include it.
- Use absolute paths in client configs. MCP clients start the server from an unpredictable
  working directory.
- Only read-only Moodle calls are part of installation (`--check`, `moodle_site_info`). Do not
  call write tools to "test" the install.

Below, `<REPO>` is the absolute path of this repository (the folder containing `pyproject.toml`),
e.g. `C:\src\moodle-mcp`.

## 1. Prerequisites

```bash
uv --version
```

Check: prints `uv 0.9` or newer. If it's missing, install uv
(<https://docs.astral.sh/uv/getting-started/installation/>) or ask the user to. Python 3.13 does not
need to be preinstalled; uv fetches it (the repository pins it in `.python-version`).

## 2. Install dependencies

```bash
uv sync --directory <REPO>
```

Check: exits 0 and creates `<REPO>/.venv`.

## 3. Credentials

If `<REPO>/.env` does not exist, copy the template:

```bash
cp <REPO>/.env.example <REPO>/.env
```

Then **ask the user** to open `<REPO>/.env` and fill in `MOODLE_URL`, `MOODLE_USERNAME` and
`MOODLE_PASSWORD`, and to tell you when they're done. Mention that:

- the account needs a Moodle password (accounts that only sign in with Google/SSO won't work);
- `MOODLE_READ_ONLY=true` makes the assistant read-only, if they want that.

Check that the keys are set without revealing values:

```bash
sed -E 's/=.+/=<set>/' <REPO>/.env
```

## 4. Verify the login

```bash
uv run --directory <REPO> moodle-mcp --check
```

Check: the first line starts with `OK:` and shows the site name, user and number of tools. On
`FAILED`, see [Troubleshooting](#troubleshooting); do not register the server until this passes.

## 5. Register with the MCP client

Ask the user which client(s) to set up if it isn't clear. Ask whether they want **read-only**
mode (add `--read-only` after `moodle-mcp`), unless they already said so.

### Claude Code

User scope (available in every project):

```bash
claude mcp add --transport stdio --scope user moodle -- uv run --directory <REPO> moodle-mcp
```

Use `--scope project` instead to write a shareable `.mcp.json` into the current project, or
`--scope local` for this project only.

Check:

```bash
claude mcp get moodle
```

It should show the command and a connected status. If `moodle` already exists, ask before
replacing it (`claude mcp remove moodle --scope <scope>`, then add again).

### Claude Desktop

Config file:

| OS | Path |
|---|---|
| Windows | `%APPDATA%\Claude\claude_desktop_config.json` |
| macOS | `~/Library/Application Support/Claude/claude_desktop_config.json` |

Read the file first (create it as `{}` if it doesn't exist) and **merge** this entry into
`mcpServers`, keeping every other server and setting:

```json
{
  "mcpServers": {
    "moodle": {
      "command": "uv",
      "args": ["run", "--directory", "<REPO>", "moodle-mcp"]
    }
  }
}
```

- In JSON, escape Windows backslashes: `"C:\\src\\moodle-mcp"`.
- Claude Desktop may not inherit the shell `PATH`. If the server fails to start, replace `"uv"`
  with the absolute path from `where uv` (Windows) or `which uv` (macOS/Linux).

Check: the file still parses as JSON. Then ask the user to fully quit and restart Claude Desktop.

### Other MCP clients

Any client that launches stdio servers works with command `uv` and arguments
`run --directory <REPO> moodle-mcp` (plus `--read-only` if wanted).

## 6. Confirm it works

In the client, call the `moodle_site_info` tool (in Claude Code you can ask: "use the moodle
server's moodle_site_info tool"). Check: it returns the site name and the user's name. Report
to the user the client(s) configured, the scope, whether read-only is on, and the tool count
shown by `--check`.

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `invalid configuration: MOODLE_URL: Field required` (or USERNAME/PASSWORD) | `.env` missing or incomplete, or not in `<REPO>`. Ask the user to fill it in. |
| `MOODLE_URL uses plain http` | Use the `https://` URL. Only set `MOODLE_ALLOW_HTTP=true` if the user insists. |
| `Moodle login failed: … [invalidlogin]` | Wrong username/password, or an SSO-only account. The user must fix `.env` or set a Moodle password. |
| `[servicenotavailable]` / `[enablewsdisabled]` | The site doesn't offer the mobile web service; nothing to fix locally. Tell the user. |
| `network error …` / `HTTP 403` | Check the URL and connectivity; a proxy or firewall may block it. Keep the default `MOODLE_USER_AGENT`. |
| Client shows the server as failed, but `--check` passes | The client can't find `uv` (use its absolute path) or the `--directory` path is wrong or relative. |
| Tools missing, e.g. `save_grade` | The server runs read-only (`--read-only` or `MOODLE_READ_ONLY=true`). |

Logs go to the client's MCP log (stderr). For more detail, add `--log-level INFO` to the args;
the logs never contain the password or token.
