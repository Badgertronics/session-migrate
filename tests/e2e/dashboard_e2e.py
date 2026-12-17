"""End-to-end browser test for the Session Migrate Console dashboard.

Run with the dashboard server already running, e.g.::

    python tests/e2e/dashboard_e2e.py            # uses $SMIGRATE_GUI_URL or :8765
    # or, letting the helper manage the server:
    python scripts/with_server.py \\
        --server "uv run python -m session_migrate.gui --no-browser --port 8976" \\
        --port 8976 -- python tests/e2e/dashboard_e2e.py

Exits non-zero on the first failed assertion. Screenshots are written to
the directory given by $SMIGRATE_E2E_OUT (default: a temp folder).

The quick-transfer step performs a real transfer, so point CODEX_HOME at
a throwaway directory in the server's environment before launching (the
helper inherits your shell environment) to keep your real agent homes
clean.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURE = REPO_ROOT / "tests" / "fixtures" / "claude-2.1.209" / "basic.jsonl"
SESSION_ID = "10000000-0000-4000-8000-000000000000"
BASE_URL = os.environ.get("SMIGRATE_GUI_URL", "http://127.0.0.1:8976")
OUT_DIR = Path(os.environ.get("SMIGRATE_E2E_OUT") or tempfile.mkdtemp(prefix="smigrate-e2e-"))
OUT_DIR.mkdir(parents=True, exist_ok=True)

console_errors: list[str] = []


def check(condition: bool, label: str) -> None:
    print(("PASS " if condition else "FAIL ") + label)
    if not condition:
        raise AssertionError(label)


def main() -> int:
    work = Path(tempfile.mkdtemp(prefix="smigrate-e2e-work-"))
    fake_claude_home = work / "claude-home"
    project = fake_claude_home / "projects" / "-work"
    project.mkdir(parents=True)
    shutil.copy(FIXTURE, project / f"{SESSION_ID}.jsonl")
    catalog_db = work / "catalog.sqlite3"
    convert_output = work / "converted" / "rollout.jsonl"
    codex_home = work / "codex-home"
    extra_root = work / "extra-claude-home"
    extra_root.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        context = browser.new_context(
            viewport={"width": 1366, "height": 860},
            permissions=["clipboard-read", "clipboard-write"],
        )
        page = context.new_page()

        def _on_console(msg) -> None:
            # The deliberate invalid-path check makes the API answer 400,
            # which Chromium logs as a failed resource. That one expected
            # line is not a UI bug; every other console error fails the run.
            if msg.type == "error" and "status of 400" not in msg.text:
                console_errors.append(msg.text)

        page.on("console", _on_console)
        page.on("pageerror", lambda exc: console_errors.append(str(exc)))
        failed_responses: list[str] = []

        def _on_response(response) -> None:
            if response.status < 400:
                return
            detail = ""
            if "/api/" in response.url:
                with contextlib.suppress(Exception):  # diagnostics only
                    detail = " " + response.text()[:240]
            failed_responses.append(f"{response.status} {response.url}{detail}")

        page.on("response", _on_response)

        # Not networkidle: the console intentionally keeps background requests
        # (session previews, job polling) running, so explicit waits are used.
        page.goto(BASE_URL, wait_until="load")
        check("Session Migrate Console" in page.title(), "page title")
        page.locator("#engine-text").wait_for(state="visible")
        check(
            "online" in page.locator("#engine-text").inner_text().lower(), "engine reports online"
        )
        page.screenshot(path=str(OUT_DIR / "01-overview.png"), full_page=True)

        # Seed an isolated catalog through the API (UI flows below use it).
        seeded = page.evaluate(
            """async ({db, home}) => {
              const res = await fetch('/api/catalog/refresh', {
                method: 'POST', headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({catalog_path: db, claude_root: home,
                                      no_auto_roots: true})});
              return {status: res.status, body: await res.json()};
            }""",
            {"db": str(catalog_db), "home": str(fake_claude_home)},
        )
        if not (seeded["status"] == 200 and seeded["body"].get("data", {}).get("root_errors") == 0):
            print(f"seed diagnostic: status={seeded['status']} body={seeded['body']}")
        check(
            seeded["status"] == 200 and seeded["body"]["data"]["root_errors"] == 0,
            "seed catalog refresh",
        )

        # ---- streamed refresh job shows a live progress log -----------
        job_check = page.evaluate(
            """async ({db, home}) => {
              const start = await fetch('/api/catalog/refresh', {
                method: 'POST', headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({catalog_path: db, claude_root: home,
                                      no_auto_roots: true, stream: true})});
              if (start.status !== 200) return {error: 'start ' + start.status};
              const {job} = await start.json();
              for (let i = 0; i < 200; i++) {
                await new Promise((r) => setTimeout(r, 300));
                const poll = await fetch('/api/jobs/' + encodeURIComponent(job.id));
                const body = await poll.json();
                if (body.job.status !== 'running') {
                  return {status: body.job.status, lines: body.job.lines};
                }
              }
              return {error: 'timeout'};
            }""",
            {"db": str(catalog_db), "home": str(fake_claude_home)},
        )
        check(job_check.get("status") == "done", "streamed refresh job completes")
        job_log = "\n".join(job_check.get("lines") or [])
        check("files" in job_log and "scanning" in job_log, "refresh log shows progress")

        # ---- every nav page opens -------------------------------------
        for page_id, title in [
            ("inspect", "Inspect"),
            ("convert", "Convert"),
            ("import", "Import"),
            ("transfer", "Transfer"),
            ("catalog", "Catalog"),
            ("formats", "Formats"),
            ("activity", "Activity"),
            ("overview", "Transfer a session"),
        ]:
            page.locator(f'[data-nav="{page_id}"]').click()
            page.locator(f'[data-page="{page_id}"]').wait_for(state="visible")
            check(page.locator("#page-title").inner_text() == title, f"nav opens {title}")

        # ---- shell: theme + collapsible sidebar -------------------------
        page.locator('[data-nav="overview"]').click()
        page.locator("#theme-toggle").click()  # system -> light
        check(
            page.evaluate("() => document.documentElement.dataset.themePreference") == "light"
            and page.evaluate("() => document.documentElement.dataset.theme") == "light",
            "theme toggle switches to light",
        )
        page.locator("#theme-toggle").click()  # light -> dark
        check(
            page.evaluate("() => document.documentElement.dataset.theme") == "dark",
            "theme toggle switches to dark",
        )
        page.screenshot(path=str(OUT_DIR / "00-dark-mode.png"), full_page=True)
        page.locator("#theme-toggle").click()  # dark -> system
        check(
            page.evaluate("() => document.documentElement.dataset.themePreference") == "system",
            "theme toggle returns to system",
        )
        page.locator("#btn-sidebar-toggle").click()
        check(
            page.locator("#app").evaluate("(el) => el.classList.contains('is-collapsed')"),
            "sidebar collapses",
        )
        page.locator("#btn-sidebar-toggle").click()
        check(
            not page.locator("#app").evaluate("(el) => el.classList.contains('is-collapsed')"),
            "sidebar expands again",
        )

        # ---- quick transfer on the first page ---------------------------
        # Point the dashboard at the seeded catalog first (the setting lives
        # on the Catalog page), then walk the simple flow.
        page.locator('[data-nav="catalog"]').click()
        page.locator(".catalog-db-setting summary").click()
        page.locator("#settings-catalog-path").fill(str(catalog_db))
        page.locator("#btn-settings-save").click()
        catalog_options = page.locator("#catalog-format option").all_inner_texts()
        check(
            any("Antigravity CLI" in text for text in catalog_options)
            and any("Antigravity Desktop" in text for text in catalog_options),
            "catalog filter offers both Antigravity sections",
        )
        page.locator('[data-nav="overview"]').click()
        # Antigravity is split into two selectable sections (CLI/Desktop) for
        # sources; only the CLI is a writable destination.
        check(
            page.locator("#quick-source-options .harness-option").count() == 19,
            "19 source harness choices (Antigravity CLI + Desktop)",
        )
        check(
            page.locator("#quick-target-options .harness-option").count() == 18,
            "18 destination harness choices",
        )
        check(
            page.locator(
                '#quick-source-options .harness-option[data-value="antigravity-cli"]'
            ).count()
            == 1
            and page.locator(
                '#quick-source-options .harness-option[data-value="antigravity-desktop"]'
            ).count()
            == 1,
            "Antigravity CLI and Desktop are separate source sections",
        )
        check(
            page.locator(
                '#quick-target-options .harness-option[data-value="antigravity-desktop"]'
            ).count()
            == 0,
            "Antigravity Desktop is not offered as a destination",
        )

        def pick_harness(kind: str, value: str) -> None:
            page.locator(f"#quick-{kind}-trigger").click()
            page.locator(f'#quick-{kind}-options .harness-option[data-value="{value}"]').click()

        pick_harness("source", "antigravity-desktop")
        page.wait_for_function(
            "() => document.querySelector('#quick-sessions-empty')"
            " && !document.querySelector('#quick-sessions-empty').hidden"
            " && document.querySelector('#quick-sessions-empty')"
            ".textContent.includes('Antigravity Desktop')",
            timeout=60_000,
        )
        check(True, "Desktop section lists only the Desktop store")
        pick_harness("source", "antigravity-cli")
        page.wait_for_function(
            "() => document.querySelector('#quick-sessions-empty')"
            " && document.querySelector('#quick-sessions-empty')"
            ".textContent.includes('Antigravity CLI')",
            timeout=60_000,
        )
        check(True, "CLI section lists only the CLI store")
        pick_harness("source", "claude")
        page.wait_for_function(
            "() => document.querySelectorAll('#quick-sessions-list .quick-session').length === 1",
            timeout=60_000,
        )
        check(True, "quick flow lists the seeded claude session")
        sessions_text = page.locator("#quick-sessions-list").inner_text()
        check(SESSION_ID[:8] in sessions_text, "session row shows the session id")

        # ---- lazily loaded conversation previews -----------------------
        page.wait_for_function(
            "() => { const el = document.querySelector('[data-preview]');"
            " return el && !el.classList.contains('is-loading')"
            " && el.textContent.includes('ALPHA-1042'); }",
            timeout=60_000,
        )
        check(True, "session row shows a conversation preview snippet")
        page.locator("#quick-sessions-list .session-more").first.click()
        page.locator("#conversation-modal").wait_for(state="visible")
        page.wait_for_function(
            "() => (document.querySelector('#conversation-body')?.textContent || '')"
            ".includes('ALPHA-1042')",
            timeout=60_000,
        )
        check(True, "conversation modal shows the session messages")
        page.locator("#btn-conversation-more").click()
        page.wait_for_function(
            "() => (document.querySelector('#conversation-body')?.textContent || '')"
            ".includes('post-compaction')",
            timeout=60_000,
        )
        check(True, "full conversation loads on demand")
        page.locator("#btn-conversation-close").click()
        page.locator("#conversation-modal").wait_for(state="hidden")

        page.locator("#quick-sessions-list .quick-session input").first.check()
        pick_harness("target", "codex")
        transfer_btn = page.locator("#btn-quick-transfer")
        check(transfer_btn.is_enabled(), "transfer button enables after picking a session")
        check("Transfer to Codex" in transfer_btn.inner_text(), "transfer button names the target")
        page.screenshot(path=str(OUT_DIR / "01-overview-quick.png"), full_page=True)
        transfer_btn.click()
        page.locator("#quick-result").wait_for(state="visible", timeout=120_000)
        quick_result = page.locator("#quick-result").inner_text()
        check("Transfer complete" in quick_result, "quick transfer completes")
        check("New session ID" in quick_result, "quick transfer shows the new session id")
        codex_home_env = os.environ.get("CODEX_HOME")
        if codex_home_env:
            installed = list(Path(codex_home_env).rglob("*.jsonl"))
            check(len(installed) >= 1, "quick transfer installed a codex session file")
        else:
            print("WARN CODEX_HOME not set; quick transfer used the default codex home")

        # ---- formats page ---------------------------------------------
        page.locator('[data-nav="formats"]').click()
        tiles = page.locator(".format-tile")
        tiles.first.wait_for(state="visible")
        check(tiles.count() == 19, "19 format tiles (Antigravity split into CLI/Desktop)")
        check(
            page.locator('.format-tile:has-text("Antigravity Desktop")').count() == 1
            and page.locator('.format-tile:has-text("Antigravity CLI")').count() == 1,
            "Antigravity CLI and Desktop tiles are separate",
        )
        page.locator("#formats-filter").fill("codex")
        page.wait_for_timeout(200)
        check(page.locator(".format-tile").count() == 1, "format filter by id narrows to codex")
        page.locator("#formats-filter").fill("Claude Code")
        page.wait_for_timeout(200)
        check(page.locator(".format-tile").count() == 1, "format filter by label narrows")
        page.locator("#formats-filter").fill("")
        page.wait_for_timeout(200)
        check(page.locator(".format-tile").count() == 19, "format filter clears to all 19 tiles")
        page.screenshot(path=str(OUT_DIR / "02-formats.png"), full_page=True)

        # ---- inspect: valid -------------------------------------------
        page.locator('[data-nav="inspect"]').click()
        page.locator("#inspect-path").fill(str(FIXTURE))
        page.locator("#btn-inspect").click()
        page.locator("#inspect-result").wait_for(state="visible", timeout=60_000)
        result_text = page.locator("#inspect-result").inner_text()
        check("Claude Code (claude)" in result_text, "inspect shows detected format")
        check(SESSION_ID in result_text, "inspect shows session id")
        page.screenshot(path=str(OUT_DIR / "03-inspect.png"), full_page=True)

        # ---- inspect: invalid path shows inline error ------------------
        page.locator("#inspect-path").fill(str(work / "missing.jsonl"))
        page.locator("#btn-inspect").click()
        page.locator("#inspect-error").wait_for(state="visible", timeout=60_000)
        check(
            "does not exist" in page.locator("#inspect-error").inner_text(),
            "inspect invalid path error",
        )

        # ---- convert with confirm modal --------------------------------
        page.locator('[data-nav="convert"]').click()
        page.locator("#convert-path").fill(str(FIXTURE))
        page.locator("#convert-format").select_option("")
        page.locator("#convert-to").select_option("codex")
        page.locator("#convert-output").fill(str(convert_output))
        page.locator("#btn-convert").click()
        page.locator("#confirm-modal").wait_for(state="visible")
        check(
            "Write converted file" in page.locator("#confirm-title").inner_text(),
            "convert asks for confirmation",
        )
        page.locator("#confirm-ok").click()
        page.locator("#convert-result").wait_for(state="visible", timeout=120_000)
        check(
            "Convert complete" in page.locator("#convert-result").inner_text(), "convert completes"
        )
        check(convert_output.is_file(), "converted file exists on disk")
        check(
            Path(str(convert_output) + ".session-migrate.json").is_file(), "manifest exists on disk"
        )

        # ---- import dry-run (no modal, nothing installed) --------------
        page.locator('[data-nav="import"]').click()
        check(page.locator("#import-dry-run").is_checked(), "import dry-run defaults on")
        page.locator("#import-path").fill(str(FIXTURE))
        page.locator("#import-to").select_option("codex")
        page.locator("#import-home").fill(str(codex_home))
        page.locator("#btn-import").click()
        page.locator("#import-result").wait_for(state="visible", timeout=120_000)
        check(
            "dry run" in page.locator("#import-result").inner_text().lower(),
            "import dry-run result",
        )
        installed = list(codex_home.rglob("*.jsonl")) if codex_home.exists() else []
        check(installed == [], "import dry-run installs nothing")

        # ---- catalog: list / search / details / roots ------------------
        page.locator('[data-nav="catalog"]').click()
        page.locator("#settings-catalog-path").fill(str(catalog_db))
        page.locator("#btn-settings-save").click()
        page.locator("#btn-catalog-list").click()
        page.locator("#catalog-table-body tr").first.wait_for(state="visible", timeout=60_000)
        check(
            "claude" in page.locator("#catalog-table-body").inner_text(),
            "catalog lists seeded session",
        )
        check(page.locator("#catalog-table-body tr").count() == 1, "catalog has 1 seeded row")

        page.locator("#catalog-query").fill("10000000")
        page.locator("#btn-catalog-search").click()
        page.wait_for_timeout(800)
        check(page.locator("#catalog-table-body tr").count() == 1, "catalog search narrows")
        page.screenshot(path=str(OUT_DIR / "04-catalog.png"), full_page=True)

        page.locator("[data-catalog-details]").first.click()
        page.locator("#details-modal").wait_for(state="visible")
        page.wait_for_timeout(800)
        check(
            SESSION_ID in page.locator("#details-body").inner_text(),
            "catalog details show full session id",
        )

        # ---- transfer via details button (dry run) ----------------------
        page.locator("#btn-details-transfer").click()
        page.locator('[data-page="transfer"]').wait_for(state="visible")
        catalog_value = page.locator("#transfer-catalog-id").input_value()
        check(len(catalog_value) >= 8, "details prefill transfer catalog id")
        page.locator("#transfer-to").select_option("codex")
        page.locator("#form-transfer .advanced summary").click()
        page.locator("#transfer-home").fill(str(work / "transfer-home"))
        check(page.locator("#transfer-dry-run").is_checked(), "transfer dry-run defaults on")
        page.locator("#btn-transfer").click()
        page.locator("#transfer-result").wait_for(state="visible", timeout=120_000)
        check(
            "Transfer (dry run) complete" in page.locator("#transfer-result").inner_text(),
            "transfer dry-run completes",
        )
        page.screenshot(path=str(OUT_DIR / "05-transfer.png"), full_page=True)

        # ---- transfer validation ----------------------------------------
        page.locator("#transfer-catalog-id").fill("")
        page.locator("#btn-transfer").click()
        page.locator("#transfer-select-error").wait_for(state="visible")
        check(
            "catalog ID" in page.locator("#transfer-select-error").inner_text(),
            "transfer empty catalog id error",
        )

        # ---- roots add/remove through the UI ----------------------------
        page.locator('[data-nav="catalog"]').click()
        page.locator("#root-path").fill(str(extra_root))
        page.locator("#root-format").select_option("claude")
        page.locator("#btn-root-add").click()
        page.locator("#roots-list").get_by_text("extra-claude-home").first.wait_for(
            state="visible", timeout=60_000
        )
        check(True, "root add appears in list")
        page.locator("[data-root-remove]").last.click()
        page.locator("#confirm-modal").wait_for(state="visible")
        page.locator("#confirm-ok").click()
        try:
            page.wait_for_function(
                "() => !document.querySelector('#roots-list')"
                ".textContent.includes('extra-claude-home')",
                timeout=30_000,
            )
            removed = True
        except Exception:
            print("roots list after remove:", page.locator("#roots-list").inner_text())
            removed = False
        check(removed, "root remove clears the row")

        # ---- activity log -----------------------------------------------
        page.locator('[data-nav="activity"]').click()
        page.locator("#activity-list").wait_for(state="visible")
        activity_text = page.locator("#activity-list").inner_text()
        check(
            "Inspect" in activity_text and "Convert" in activity_text, "activity records operations"
        )
        page.locator("#btn-activity-clear").click()
        page.locator("#confirm-modal").wait_for(state="visible")
        page.locator("#confirm-ok").click()
        page.locator("#activity-empty").wait_for(state="visible")
        check(
            "No activity yet" in page.locator("#activity-empty").inner_text(),
            "activity clear works",
        )

        # ---- mobile viewport: no page-level horizontal overflow ----------
        mobile = context.new_page()
        mobile.set_viewport_size({"width": 390, "height": 844})
        mobile.goto(BASE_URL, wait_until="load")
        mobile.wait_for_timeout(600)
        overflow = mobile.evaluate("() => document.documentElement.scrollWidth - window.innerWidth")
        check(overflow <= 1, f"mobile first page has no horizontal overflow (overflow={overflow})")
        # The sidebar is off-canvas on mobile; open it from the topbar first.
        check(
            not mobile.locator("#sidebar").evaluate("(el) => el.classList.contains('is-open')"),
            "mobile sidebar starts hidden",
        )
        mobile.locator("#btn-sidebar-mobile").click()
        mobile.locator("#sidebar-backdrop").wait_for(state="visible")
        check(
            mobile.locator("#sidebar").evaluate("(el) => el.classList.contains('is-open')"),
            "mobile menu opens the sidebar",
        )
        mobile.locator('[data-nav="catalog"]').click()
        mobile.wait_for_timeout(400)
        check(
            mobile.locator("#sidebar-backdrop").is_hidden(),
            "mobile sidebar closes after navigation",
        )
        overflow = mobile.evaluate("() => document.documentElement.scrollWidth - window.innerWidth")
        check(overflow <= 1, f"mobile catalog has no horizontal overflow (overflow={overflow})")
        mobile.screenshot(path=str(OUT_DIR / "06-mobile-catalog.png"), full_page=True)

        context.close()
        browser.close()

    if failed_responses:
        print("HTTP responses >= 400:", failed_responses)
    check(console_errors == [], f"no console/page errors (got: {console_errors[:3]})")
    print(f"E2E PASSED — screenshots in {OUT_DIR}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
