"""Tests for the local graphical dashboard server (session_migrate.gui)."""

from __future__ import annotations

import http.client
import json
import shutil
import threading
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
    ):
        assert marker in html
    for asset, needle in (("/static/app.css", ".sidebar"), ("/static/app.js", "navigate")):
        status, _ctype, raw = _request(gui_base, "GET", asset)
        assert status == 200
        assert needle in raw.decode()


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
