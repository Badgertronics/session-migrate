# Graphical dashboard (Session Migrate Console)

A desktop-like local web dashboard for `session-migrate`, added by the
[Badgertronics fork](https://github.com/Badgertronics/session-migrate) of
[xhluca/session-migrate](https://github.com/xhluca/session-migrate). It lets
you do everything the terminal tool does — inspect, convert, import,
transfer, and browse the session catalog — from a graphical interface,
without learning CLI flags.

The dashboard has **no runtime dependencies** beyond the existing
`session-migrate` package (Python standard library only) and works fully
offline.

## Run it

Installed package:

```bash
session-migrate-gui            # or the shorthand:
smigrate-gui
```

From a source clone (Python 3.11+), the bundled launchers handle the
`src/` layout automatically — use them instead of plain
`python -m session_migrate.gui`, which fails with `ModuleNotFoundError`
until the package is installed:

```bash
# Windows double-click launcher:
smigrate-gui.bat
# Linux/macOS:
./smigrate-gui.sh
# …or with uv (installs the project into its environment first):
uv run python -m session_migrate.gui
# …or after `pip install -e .`, plain module mode works too:
python -m session_migrate.gui
```

The console prints its local URL (default `http://127.0.0.1:8765/`) and
opens it in your browser. If the preferred port is busy it walks upward to
the next free port. Options:

```text
--host HOST     loopback only (127.0.0.1, localhost, ::1); default 127.0.0.1
--port PORT     preferred port (default 8765; 0 = pick a free port)
--timeout SECS  per-operation timeout (default 300)
--no-browser    print the URL without opening a browser tab
```

Press `Ctrl+C` to stop.

## Pages

| Page | What it does | CLI equivalent |
| --- | --- | --- |
| Quick Transfer (first page) | Three steps and one button: pick your current harness, choose a session from its list, pick the destination harness, transfer | `catalog list` + `transfer --catalog-id` |
| Inspect | Structural summary of a transcript: format, records, roles, tool counts, hashes. Never prints message text | `inspect --json` |
| Convert | Write a standalone target file plus its `.session-migrate.json` manifest; asks before writing | `convert` |
| Import | Install into the target tool's native store. **Dry-run is on by default**; a real install asks for confirmation | `import` |
| Transfer | Find a session by catalog ID, by title, or by native ID + source format, then import it (dry-run default) | `transfer` |
| Catalog | Refresh, list, and search indexed sessions; open entry details; add/remove extra roots; jump from an entry straight into Transfer | `catalog refresh/list/search/show/roots` |
| Formats | All eighteen harnesses with source/target tags; one click sets a format as source or target everywhere. Split stores appear separately: **Antigravity CLI** and **Antigravity Desktop** | — |
| Activity | Local log of every operation you ran, with expandable engine output | — |

Results show the new session ID, output and manifest paths (with copy
buttons), warning lists, and dropped/transformed-event counts — the same
content-free manifest data the CLI prints.

The landing page is deliberately minimal: **1** pick your current harness,
**2** pick one of its sessions (use *Refresh sessions* if the list is
empty — it rescans your agent homes), **3** pick the destination harness,
then press the single Transfer button. It performs a real transfer (no
dry-run on this page; the Transfer page below keeps the dry-run-first
workflow for careful work).

Antigravity appears as two separate selectable sections, **Antigravity
CLI** and **Antigravity Desktop**, each scoped to its own native store.
The Desktop app's sessions are read-only: it is listed as a source, never
as a destination, because its picker/search indexes have no validated
writer. Every other harness behaves as before.

Harnesses are chosen from searchable dropdowns that show each harness's
logo. Each session row shows its title, ID, date, and a one-line snippet
of the conversation start; the chat button opens the conversation, and
*Show full conversation* loads the whole (bounded) transcript. Previews
are read on demand and never stored in the catalog.

## Interface

- **Themes:** light, dark, or follow the system theme (the sun/moon/monitor
  button in the top bar cycles them). The choice is remembered per browser.
- **Collapsible sidebar:** the panel button collapses the navigation to an
  icon rail on desktop; on narrow screens the sidebar opens as an overlay
  from the menu button.
- **Refresh log:** catalog refresh runs as a background job and streams a
  live log (each root, then "x/y files"), so a first full scan of a large
  store cannot time out.

## Safety model

This is a single-user desktop app, not a hosted service:

- It binds to loopback only and rejects non-loopback `Host` headers and
  cross-origin `Origin` headers, blocking DNS-rebinding/CSRF tricks from
  other websites.
- Every operation runs the real `session_migrate` CLI as a subprocess with
  an argument list (never a shell), so GUI behaviour matches the terminal
  exactly: the source session is never modified and existing target files
  are never overwritten.
- Import and Transfer default to **dry-run**; disabling it requires an
  explicit confirmation dialog.
- The catalog's sensitive fields (paths, working directories) stay hidden
  unless you tick *Include paths*.
- The activity log and the optional custom catalog-database path are stored
  only in your browser's local storage.

Form fields that the CLI would only reject late (for example a `--home` for
OpenCode/Kilo, which must use the official CLI) are caught immediately with
a plain-language explanation.

## Native file picker

Path fields have **Browse…** buttons that open your operating system's
native file/folder dialog (via Tkinter). If the picker is unavailable
(headless machine, no Tk), the dashboard tells you and you can paste the
path instead — everything else works the same.

## Catalog database

By default the dashboard uses the CLI's default private catalog. To use a
different catalog file, paste its path into **Catalog database** in the
sidebar and click *Save catalog setting*; the table and roots list reload
from that database.

## Testing

Backend/API tests (no browser needed):

```bash
uv run pytest tests/test_gui.py
```

Full browser end-to-end test (Playwright, drives every page and workflow —
inspect, convert, dry-run import, catalog list/search/details/roots,
transfer, activity, mobile layout, console-error check):

```bash
# terminal 1: start the dashboard
uv run python -m session_migrate.gui --no-browser --port 8976
# terminal 2:
SMIGRATE_GUI_URL=http://127.0.0.1:8976 python tests/e2e/dashboard_e2e.py
```

The E2E script writes screenshots to `$SMIGRATE_E2E_OUT` if set, otherwise
to a fresh temporary directory, and exits non-zero on the first failure.

## Troubleshooting

- **`ModuleNotFoundError: No module named 'session_migrate'`** — you ran
  `python -m session_migrate.gui` from a source clone without installing
  the package. Use `smigrate-gui.bat` / `./smigrate-gui.sh` (they put
  `src/` on `PYTHONPATH`), `uv run python -m session_migrate.gui`, or
  `pip install -e .` first.
- **“Engine unreachable”** — the server process died or the tab outlived
  it. Restart the dashboard command and reload.
- **Port skipped to a different number** — the printed URL is the one to
  use; the browser tab opens it automatically.
- **Catalog looks empty** — click *Refresh catalog* first, then *List all*.
  Sessions are discovered only inside configured/registered agent homes,
  exactly like the CLI.
- **Refresh looks slow** — catalog refresh runs as a background job in the
  dashboard and shows a live log (each root, then "x/y files"). The first
  scan of a large Antigravity Desktop store can take several minutes; later
  refreshes only re-read changed files.
- **Operation timed out** — only non-refresh operations are bound by
  `--timeout`. Raise it, or run the same step from the terminal to see
  where it is slow.

## Upstream credit

All migration logic, formats, and the catalog belong to the upstream
project by xhluca (MIT). This fork adds only the graphical console in
`src/session_migrate/gui/`, its tests, and these docs; the CLI engine is
unchanged.
