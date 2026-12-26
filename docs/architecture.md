# Architecture

```
MCP client (Claude)  ──stdio──▶  MCPServer (mcp SDK 2.x)
                                   │  tools/*.py   – typed tools, trim Moodle output
                                   │  registry.py  – annotations, metadata, read-only switch
                                   ▼
                                 MoodleClient (client.py, async httpx)
                                   │  POST /login/token.php            username+password → token
                                   │  POST /webservice/rest/server.php wsfunction calls (JSON)
                                   │  POST /webservice/upload.php      draft-area uploads
                                   │  POST /webservice/pluginfile.php  file downloads
                                   ▼
                                 Moodle site
```

## Modules

| Module | Role |
|---|---|
| `config.py` | `Settings` (pydantic-settings): `MOODLE_*` env vars / `.env`, URL normalisation, refuses `http://` unless allowed |
| `client.py` | `MoodleClient`: login, `call()`, `site_info()`, `upload_file()`, `download()`; `encode_params()`; `raise_on_warnings()` |
| `errors.py` | `MoodleError`, `MoodleAuthError`, `WriteBlockedError`, all subclasses of the SDK's `ToolError` |
| `formatting.py` | HTML → text, timestamps ↔ ISO 8601, file entries, `compact()` |
| `policy.py` | `is_read_function()`: classifies function names for read-only `moodle_call` |
| `registry.py` | `Registrar.read/write/generic` decorators |
| `server.py` | `create_app(settings)`: builds client + server, registers all groups, server instructions |
| `tools/` | One module per area; each exposes `register(registrar, client)` |
| `docgen.py` | Renders `docs/tools.md` from the live tool list |
| `__main__.py` | CLI: `--check`, `--read-only`, `--env-file`, logging to stderr |

## Authentication lifecycle

1. The first tool call runs `login()`: `POST /login/token.php` with `username`, `password`,
   `service` in the form body. Redirects are not followed, so credentials are never re-sent to
   an SSO page.
2. The token is kept on the client instance (never on disk). An `asyncio.Lock` makes concurrent
   first calls log in once.
3. If a call returns `errorcode=invalidtoken` (expired or revoked), the client clears the token
   and the cached site info, logs in again, and retries that call once.
4. Login failures become `MoodleAuthError` with a hint for known codes (`invalidlogin`,
   `servicenotavailable`, …). Messages never contain the password or token.

## Calling web services

`client.call(function, params)` POSTs `wstoken`, `wsfunction`, `moodlewsrestformat=json` plus the
flattened params. Moodle's REST protocol wants nested structures as bracketed keys:

```python
{"courseids": [3], "options": [{"name": "excludecontents", "value": True}]}
# courseids[0]=3 & options[0][name]=excludecontents & options[0][value]=1
```

`None` is dropped and booleans become `1`/`0`. A JSON body with an `exception` key becomes a
`MoodleError("<function>: <message> [<errorcode>]")`. Many write functions report failure as a
list of warnings rather than an exception, so write tools pass the result through
`raise_on_warnings()`.

## Errors reaching the model

The SDK passes `ToolError` messages to the model; any other exception is reported only as
"Error executing tool X". Because all client errors subclass `ToolError`, a permission error, a
missing capability or a bad id comes back to the model as Moodle's own message, which it can
act on. Network errors are rewritten without URLs.

## Tool registration and the read-only switch

Each tool is a closure over the shared `MoodleClient`, registered with one of:

- `@reg.read(title, functions)`: `readOnlyHint=true`.
- `@reg.write(title, functions, destructive, idempotent)`: hints set accordingly. **Not
  registered** when `MOODLE_READ_ONLY=true`, so the model never sees it.
- `@reg.generic(title, read_only_hint)`: always registered and enforces read-only itself
  (`moodle_call` checks `policy.is_read_function()` and refuses unless a name has a read verb
  and no write verb; `*_view_*` functions count as writes because they log events).

Every tool carries `_meta.moodle = {group, kind, functions}`. The docs generator and the tests
read it, so the reference cannot drift from the code.

Parameters are `Annotated[..., Field(description=...)]`, so the JSON schema the client sees has
a description, and constraints, for every argument. Docstrings become tool descriptions.

## Design decisions

- **Curated tools plus an escape hatch.** 412 functions as tools would flood the model's context
  with loosely typed schemas. About 30 typed tools cover the common flows with trimmed output;
  `moodle_list_functions` + `moodle_call` reach the rest.
- **Outputs are reshaped, not raw.** HTML descriptions become plain text (with link targets),
  timestamps become ISO 8601, ids are named consistently (`course_id`, `cmid`, `assign_id`), and
  empty fields are dropped.
- **Read-modify-write for partial updates.** `mod_assign_save_submission` and
  `mod_assign_save_grade` overwrite every plugin's data, so omitting the online text would
  clear it. `save_submission` sends back the current text and re-uploads the current files for
  any part you don't change. `save_grade` does the same for the feedback comment.
- **Token in POST bodies only.** Moodle accepts `token` as a POST field on
  `webservice/pluginfile.php`, so downloads never put it in a URL, where httpx's INFO logging
  or proxies could record it. `resolve_file_url()` refuses any host other than the configured
  site.
- **Downloads stay in one folder.** `download_file` is a read tool, so clients may run it without
  asking. `save_dir` is therefore confined to `MOODLE_DOWNLOAD_DIR`: `_resolve_folder()` checks the
  path before anything is fetched, and again with symlinks resolved.
- **Credentials are redacted from raw results.** `moodle_call` passes results through
  `redact_secrets()`, because e.g. `core_webservice_get_site_info` includes the user's private
  access key.
- **Custom User-Agent.** The KSE site answers Python's default `Python-urllib` UA with HTTP 403.
- **Lazy login.** The server starts without contacting Moodle, so a client can list tools
  offline, and a bad password shows up as a clear tool error instead of a server that won't
  start. `moodle-mcp --check` tests the login up front.

## Adding a tool

1. Find the function and its parameters: `moodle_list_functions`, then
   `<site>/admin/webservice/documentation.php` (needs admin) or Moodle's `externallib.php` /
   `classes/external/*.php` sources for your version.
2. Add a closure in the matching `tools/<area>.py` `register()`:

   ```python
   @reg.read(title="Forum discussions", functions=["mod_forum_get_forum_discussions"])
   async def list_forum_discussions(forum_id: Annotated[int, Field(gt=0, description="Forum instance id.")]) -> dict[str, Any]:
       """List a forum's discussions, newest first."""
       raw = await client.call("mod_forum_get_forum_discussions", {"forumid": forum_id})
       return {"discussions": [compact({...}) for d in raw.get("discussions", [])]}
   ```

   Use `@reg.write(..., destructive=..., idempotent=...)` for anything that changes data, and
   `raise_on_warnings()` on its result.
3. Add a test in `tests/test_tools.py` with `moodle.on("<function>", <fake response>)` and assert
   on `moodle.calls_to("<function>")`.
4. `uv run python -m moodle_mcp.docgen` to refresh `docs/tools.md`, then update the tool count in
   `tests/test_tools.py` and the README table.
