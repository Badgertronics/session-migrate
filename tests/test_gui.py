"""Tests for the local graphical dashboard server (session_migrate.gui)."""

from __future__ import annotations

import http.client
import json
import shutil
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from session_migrate import __version__
from session_migrate.gui.server import create_server, format_catalog

FIXTURE = Path(__file__).parent / "fixtures" / "claude-2.1.209" / "basic.jsonl"
FIXTURE_SESSION_ID = "10000000-0000-4000-8000-000000000000"


@pytest.fixture(scope="module")
def gui_base():
    server = create_server("127.0.0.1", 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address[:2]
    yield f"http://{host}:{port}"
    server.shutdown()
    server.server_close()


def _request(base: str, method: str, path: str, body=None, headers=None):
    data = None
    req_headers = dict(headers or {})
    if body is not None:
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        req_headers["Content-Type"] = "application/json"
    request = urllib.request.Request(base + path, data=data, method=method, headers=req_headers)
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            return response.status, response.headers.get_content_type(), response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers.get_content_type(), exc.read()


def _json(base: str, method: str, path: str, body=None, headers=None):
    status, _ctype, raw = _request(base, method, path, body, headers)
    return status, json.loads(raw.decode())


def test_format_catalog_has_eighteen_formats() -> None:
    formats = format_catalog()
    assert len(formats) == 18
    assert {f["id"] for f in formats} == {
        "claude",
        "codex",
        "pi",
        "omp",
        "opencode",
        "copilot",
        "antigravity",
        "cursor",
        "vibe",
        "muse",
        "qwen",
        "kimi",
        "grok",
        "kilo",
        "openhands",
        "hermes",
        "mastracode",
        "devin",
    }
    assert all(f["source"] and f["target"] for f in formats)


def test_antigravity_has_two_selectable_sections() -> None:
    """CLI and Desktop are separate front-end entries over one engine format."""

    formats = {f["id"]: f for f in format_catalog()}
    antigravity = formats["antigravity"]
    variants = {v["id"]: v for v in antigravity["variants"]}
    assert set(variants) == {"antigravity-cli", "antigravity-desktop"}
    assert all(v["format"] == "antigravity" for v in variants.values())
    assert variants["antigravity-cli"]["source"] is True
    assert variants["antigravity-cli"]["target"] is True
    assert variants["antigravity-desktop"]["source"] is True
    assert variants["antigravity-desktop"]["target"] is False
    assert variants["antigravity-cli"]["root"].endswith("antigravity-cli")
    assert variants["antigravity-desktop"]["root"].endswith("antigravity")
    # Every other format keeps exactly one identity variant.
    for fmt_id, entry in formats.items():
        if fmt_id != "antigravity":
            assert [v["id"] for v in entry["variants"]] == [fmt_id]


def test_health_endpoint(gui_base: str) -> None:
    status, payload = _json(gui_base, "GET", "/api/health")
    assert status == 200
    assert payload["ok"] is True
    assert payload["version"] == __version__
    assert len(payload["formats"]) == 18


def test_index_and_static_assets(gui_base: str) -> None:
    status, ctype, raw = _request(gui_base, "GET", "/")
    assert status == 200 and ctype == "text/html"
    html = raw.decode()
    for marker in (
        "Session Migrate Console",
        "inspect-path",
        "convert-to",
        "import-dry-run",
        "transfer-catalog-id",
        "catalog-table-body",
        "formats-grid",
        "btn-catalog-refresh",
        'data-nav="transfer"',
        "quick-source-formats",
        "quick-sessions-list",
        "quick-target-formats",
        "btn-quick-transfer",
        "quick-source-options",
        "quick-target-options",
        "theme-toggle",
        "btn-sidebar-toggle",
        "conversation-modal",
        "harness-logo",
    ):
        assert marker in html
    assert "route-packet" not in html
    for asset, needle in (
        ("/static/app.css", ".sidebar"),
        ("/static/app.js", "navigate"),
        ("/static/theme.js", "prefers-color-scheme"),
    ):
        status, _ctype, raw = _request(gui_base, "GET", asset)
        assert status == 200
        assert needle in raw.decode()
        assert "packet" not in raw.decode()
    status, _ctype, raw = _request(gui_base, "GET", "/static/logos/claude-code.svg")
    assert status == 200 and raw.strip()


def test_static_traversal_and_unknown_routes_404(gui_base: str) -> None:
    conn = http.client.HTTPConnection(
        gui_base.split("://", 1)[1].split(":")[0],
        int(gui_base.rsplit(":", 1)[1].strip("/")),
        timeout=30,
    )
    conn.request("GET", "/static/../server.py")
    response = conn.getresponse()
    response.read()
    conn.close()
    assert response.status == 404

    status, payload = _json(gui_base, "GET", "/api/nope")
    assert status == 404 and payload["ok"] is False
    status, _ctype, _raw = _request(gui_base, "GET", "/definitely-not-here")
    assert status == 404


def test_invalid_json_and_cross_origin_rejected(gui_base: str) -> None:
    status, payload = _json(gui_base, "POST", "/api/inspect", b"{not json")
    assert status == 400 and payload["ok"] is False

    status, payload = _json(
        gui_base,
        "POST",
        "/api/inspect",
        {"path": str(FIXTURE)},
        headers={"Origin": "https://evil.example"},
    )
    assert status == 403 and payload["ok"] is False


def test_inspect_fixture_and_validation(gui_base: str) -> None:
    status, payload = _json(gui_base, "POST", "/api/inspect", {"path": str(FIXTURE)})
    assert status == 200
    assert payload["data"]["format"] == "claude"
    assert payload["data"]["session_id"] == FIXTURE_SESSION_ID
    assert payload["data"]["records"] == 9

    status, payload = _json(gui_base, "POST", "/api/inspect", {})
    assert status == 400 and "required" in payload["error"]

    status, payload = _json(gui_base, "POST", "/api/inspect", {"path": "/no/such/file.jsonl"})
    assert status == 400 and "does not exist" in payload["error"]

    status, payload = _json(
        gui_base, "POST", "/api/inspect", {"path": str(FIXTURE), "format": "nope"}
    )
    assert status == 400 and "Unsupported" in payload["error"]


def test_convert_fixture(gui_base: str, tmp_path: Path) -> None:
    output = tmp_path / "out" / "rollout.jsonl"
    status, payload = _json(
        gui_base,
        "POST",
        "/api/convert",
        {
            "path": str(FIXTURE),
            "to": "codex",
            "output": str(output),
        },
    )
    assert status == 200, payload
    assert payload["data"]["target_format"] == "codex"
    assert output.is_file()
    assert Path(str(output) + ".session-migrate.json").is_file()

    status, payload = _json(
        gui_base,
        "POST",
        "/api/convert",
        {
            "path": str(FIXTURE),
            "to": "codex",
        },
    )
    assert status == 400

    status, payload = _json(
        gui_base,
        "POST",
        "/api/convert",
        {
            "path": str(FIXTURE),
            "to": "nope",
            "output": str(tmp_path / "x.jsonl"),
        },
    )
    assert status == 400


def test_import_dry_run_and_home_guard(gui_base: str, tmp_path: Path) -> None:
    status, payload = _json(
        gui_base,
        "POST",
        "/api/import",
        {
            "path": str(FIXTURE),
            "to": "codex",
            "home": str(tmp_path / "codex-home"),
            "dry_run": True,
        },
    )
    assert status == 200, payload
    assert payload["data"]["dry_run"] is True
    # Dry run must not install anything into the target home.
    assert (
        not list((tmp_path / "codex-home").rglob("*.jsonl"))
        if (tmp_path / "codex-home").exists()
        else True
    )

    status, payload = _json(
        gui_base,
        "POST",
        "/api/import",
        {
            "path": str(FIXTURE),
            "to": "opencode",
            "home": str(tmp_path / "oc"),
            "dry_run": True,
        },
    )
    assert status == 400 and "official CLI" in payload["error"]


def test_catalog_lifecycle_and_transfer_dry_run(gui_base: str, tmp_path: Path) -> None:
    catalog_db = str(tmp_path / "catalog.sqlite3")
    claude_home = tmp_path / "claude-home"
    project_dir = claude_home / "projects" / "-work"
    project_dir.mkdir(parents=True)
    shutil.copy(FIXTURE, project_dir / f"{FIXTURE_SESSION_ID}.jsonl")

    status, payload = _json(
        gui_base,
        "POST",
        "/api/catalog/refresh",
        {
            "catalog_path": catalog_db,
            "claude_root": str(claude_home),
            "no_auto_roots": True,
        },
    )
    assert status == 200, payload
    assert payload["data"]["root_errors"] == 0

    status, payload = _json(
        gui_base,
        "POST",
        "/api/catalog/list",
        {
            "catalog_path": catalog_db,
            "include_paths": True,
            "limit": 10,
        },
    )
    assert status == 200, payload
    assert len(payload["data"]) == 1
    entry = payload["data"][0]
    assert entry["format"] == "claude"
    assert entry["session_id"] == FIXTURE_SESSION_ID

    status, payload = _json(
        gui_base,
        "POST",
        "/api/catalog/search",
        {
            "catalog_path": catalog_db,
            "query": FIXTURE_SESSION_ID[:8],
        },
    )
    assert status == 200 and len(payload["data"]) == 1

    # Root scoping separates stores of the same format (Antigravity CLI vs
    # Desktop, or any other native home) without exposing paths.
    status, payload = _json(
        gui_base,
        "POST",
        "/api/catalog/list",
        {"catalog_path": catalog_db, "roots": [str(claude_home)], "limit": 10},
    )
    assert status == 200 and len(payload["data"]) == 1
    assert payload["data"][0]["path"] is None
    status, payload = _json(
        gui_base,
        "POST",
        "/api/catalog/list",
        {
            "catalog_path": catalog_db,
            "roots": [str(tmp_path / "some-other-home")],
            "limit": 10,
        },
    )
    assert status == 200 and payload["data"] == []

    status, payload = _json(
        gui_base,
        "POST",
        "/api/catalog/show",
        {
            "catalog_path": catalog_db,
            "catalog_id": entry["catalog_id"],
            "include_paths": True,
        },
    )
    assert status == 200 and payload["data"]["catalog_id"] == entry["catalog_id"]

    # On-demand conversation previews (read-only; nothing is stored in the
    # catalog). The source file is never modified.
    source_before = Path(entry["path"]).read_bytes() if entry.get("path") else None
    status, payload = _json(
        gui_base,
        "POST",
        "/api/preview",
        {"catalog_path": catalog_db, "catalog_id": entry["catalog_id"]},
    )
    assert status == 200, payload
    assert payload["supported"] is True
    assert payload["messages"][0]["role"] == "user"
    assert "ALPHA-1042" in payload["messages"][0]["text"]
    assert payload["total_messages"] >= 1
    status, payload = _json(
        gui_base,
        "POST",
        "/api/preview",
        {"catalog_path": catalog_db, "catalog_id": entry["catalog_id"], "full": True},
    )
    assert status == 200 and len(payload["messages"]) >= 1
    if source_before is not None:
        assert Path(entry["path"]).read_bytes() == source_before
    status, payload = _json(gui_base, "POST", "/api/preview", {"catalog_id": ""})
    assert status == 400
    status, payload = _json(
        gui_base,
        "POST",
        "/api/preview",
        {"catalog_path": catalog_db, "catalog_id": "0000000000000000"},
    )
    assert status == 422

    codex_home = tmp_path / "codex-home"
    status, payload = _json(
        gui_base,
        "POST",
        "/api/transfer",
        {
            "mode": "catalog_id",
            "catalog_id": entry["catalog_id"],
            "catalog_path": catalog_db,
            "to": "codex",
            "home": str(codex_home),
            "dry_run": True,
        },
    )
    assert status == 200, payload
    assert payload["data"]["target_format"] == "codex"
    assert payload["data"]["dry_run"] is True


def test_streamed_refresh_job_reports_progress(gui_base: str, tmp_path: Path) -> None:
    """A refresh can run as a background job with a live 'x of y' log.

    Regression test for the dashboard timing out after 300 s while the
    first full scan of a large Antigravity Desktop store was still running.
    """

    catalog_db = str(tmp_path / "job-catalog.sqlite3")
    claude_home = tmp_path / "job-claude-home"
    project_dir = claude_home / "projects" / "-work"
    project_dir.mkdir(parents=True)
    shutil.copy(FIXTURE, project_dir / f"{FIXTURE_SESSION_ID}.jsonl")

    status, payload = _json(
        gui_base,
        "POST",
        "/api/catalog/refresh",
        {
            "catalog_path": catalog_db,
            "claude_root": str(claude_home),
            "no_auto_roots": True,
            "stream": True,
        },
    )
    assert status == 200, payload
    job = payload["job"]
    assert job["id"].startswith("job-")
    assert job["status"] in {"running", "done"}

    deadline = time.monotonic() + 120
    while job["status"] == "running" and time.monotonic() < deadline:
        time.sleep(0.3)
        status, payload = _json(gui_base, "GET", f"/api/jobs/{job['id']}")
        assert status == 200
        job = payload["job"]
    assert job["status"] == "done", job
    assert job["data"]["files_seen"] == 1
    log = "\n".join(job["lines"])
    assert "scanning" in log
    assert "[1/1]" in log
    assert "1/1 files" in log

    status, payload = _json(gui_base, "GET", "/api/jobs/job-does-not-exist")
    assert status == 404


def test_catalog_validation_and_roots(gui_base: str, tmp_path: Path) -> None:
    catalog_db = str(tmp_path / "cat.sqlite3")
    status, payload = _json(
        gui_base,
        "POST",
        "/api/catalog/search",
        {
            "catalog_path": catalog_db,
            "query": "  ",
        },
    )
    assert status == 400

    status, payload = _json(
        gui_base,
        "POST",
        "/api/catalog/show",
        {
            "catalog_path": catalog_db,
            "catalog_id": "",
        },
    )
    assert status == 400

    root_path = tmp_path / "extra-claude"
    root_path.mkdir()
    status, payload = _json(
        gui_base,
        "POST",
        "/api/catalog/roots",
        {
            "catalog_path": catalog_db,
            "action": "add",
            "path": str(root_path),
            "format": "claude",
        },
    )
    assert status == 200, payload
    root_id = payload["data"]["id"]

    status, payload = _json(
        gui_base,
        "POST",
        "/api/catalog/roots",
        {
            "catalog_path": catalog_db,
            "action": "list",
        },
    )
    assert status == 200 and len(payload["data"]) == 1

    status, payload = _json(
        gui_base,
        "POST",
        "/api/catalog/roots",
        {
            "catalog_path": catalog_db,
            "action": "remove",
            "root_id": root_id,
        },
    )
    assert status == 200, payload

    status, payload = _json(
        gui_base,
        "POST",
        "/api/catalog/roots",
        {
            "catalog_path": catalog_db,
            "action": "list",
        },
    )
    assert status == 200 and payload["data"] == []

    status, payload = _json(
        gui_base,
        "POST",
        "/api/catalog/roots",
        {
            "catalog_path": catalog_db,
            "action": "explode",
        },
    )
    assert status == 400


def test_transfer_validation(gui_base: str) -> None:
    status, payload = _json(
        gui_base,
        "POST",
        "/api/transfer",
        {
            "mode": "catalog_id",
            "catalog_id": "",
        },
    )
    assert status == 400

    status, payload = _json(
        gui_base,
        "POST",
        "/api/transfer",
        {
            "mode": "source_id",
            "source_id": "abc",
            "to": "codex",
        },
    )
    assert status == 400 and "source format" in payload["error"]

    status, payload = _json(gui_base, "POST", "/api/transfer", {"mode": "bogus"})
    assert status == 400


def test_launcher_scripts_put_src_on_pythonpath() -> None:
    """Clone launchers must work with a plain system Python (src/ layout)."""
    root = Path(__file__).resolve().parent.parent
    bat = (root / "smigrate-gui.bat").read_text(encoding="utf-8")
    sh = (root / "smigrate-gui.sh").read_text(encoding="utf-8")
    assert "PYTHONPATH" in bat and "src" in bat
    assert "PYTHONPATH" in sh and "src" in sh


def test_sqlite_int64_wraps_unsigned_stat_ids() -> None:
    """Python 3.14/Windows ``st_dev`` can exceed SQLite's signed INTEGER."""
    from session_migrate.catalog import _sqlite_int64

    assert _sqlite_int64(4202889663) == 4202889663
    assert _sqlite_int64((1 << 63) - 1) == (1 << 63) - 1
    assert _sqlite_int64(1 << 63) == -(1 << 63)
    assert _sqlite_int64((1 << 64) - 1) == -1
    wrapped = _sqlite_int64(13_761_455_986_617_549_247)
    assert -(1 << 63) <= wrapped < (1 << 63)


def test_catalog_refresh_tolerates_huge_stat_ids(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Catalog upserts must not OverflowError on unsigned 64-bit stat ids.

    Regression test: on Python 3.14/Windows the dashboard's catalog refresh
    failed every root with ``scan_failed`` because the raw ``st_dev`` did
    not fit in a SQLite INTEGER.
    """
    from session_migrate import catalog as catalog_module
    from session_migrate.jsonl import FileSnapshot
    from session_migrate.jsonl import file_snapshot as real_file_snapshot

    def huge_snapshot(path: Path) -> FileSnapshot:
        snap = real_file_snapshot(path)
        return FileSnapshot(
            device=13_761_455_986_617_549_247,
            inode=(1 << 64) - 1,
            size=snap.size,
            modified_ns=snap.modified_ns,
        )

    monkeypatch.setattr(catalog_module, "file_snapshot", huge_snapshot)
    claude_home = tmp_path / "claude-home"
    project_dir = claude_home / "projects" / "-work"
    project_dir.mkdir(parents=True)
    shutil.copy(FIXTURE, project_dir / f"{FIXTURE_SESSION_ID}.jsonl")

    with catalog_module.Catalog(tmp_path / "catalog.sqlite3") as catalog:
        first = catalog.refresh(claude_roots=(claude_home,), include_auto=False)
        # Without the fix this is 1 (scan_failed / OverflowError on insert).
        # The row lands as "busy" because the faked snapshot intentionally
        # disagrees with the scanner's own stat identity checks; what matters
        # here is that it is stored at all, with the wrapped device value.
        assert first.root_errors == 0
        row = catalog._connection.execute("SELECT device, inode FROM sessions").fetchone()
        assert row is not None
        assert int(row["device"]) == catalog_module._sqlite_int64(13_761_455_986_617_549_247)
        assert int(row["inode"]) == -1
        second = catalog.refresh(claude_roots=(claude_home,), include_auto=False)
        assert second.root_errors == 0


def test_directory_fsync_helpers_tolerate_windows(tmp_path: Path) -> None:
    """``_fsync_directory`` must not ``os.open`` a directory on Windows.

    Regression test: transferring a session to OpenCode (or Kilo/Hermes)
    on Windows crashed with ``PermissionError`` when finalizing the
    manifest, because two of the three ``_fsync_directory`` copies lacked
    the ``os.name == "nt"`` guard the jsonl copy already had.
    """
    from session_migrate.conversion import _fsync_directory as conversion_fsync
    from session_migrate.formats.devin import _fsync_directory as devin_fsync
    from session_migrate.jsonl import _fsync_directory as jsonl_fsync

    for fsync_directory in (conversion_fsync, devin_fsync, jsonl_fsync):
        fsync_directory(tmp_path)  # must not raise


def test_unlink_if_identity_matches_never_masks_errors(tmp_path: Path) -> None:
    """Cleanup unlink of a still-open file must not raise (WinError 32)."""
    import os

    from session_migrate.conversion import _unlink_if_identity_matches

    target = tmp_path / "reserved.json"
    target.write_bytes(b"{}")
    info = target.lstat()
    identity = (info.st_dev, info.st_ino)
    descriptor = os.open(target, os.O_RDONLY)
    try:
        _unlink_if_identity_matches(target, identity)  # must not raise
        if os.name == "nt":
            assert target.exists()  # still open; removal deferred silently
    finally:
        os.close(descriptor)
    _unlink_if_identity_matches(target, identity)
    assert not target.exists()
