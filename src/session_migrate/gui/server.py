"""Loopback-only local dashboard server wrapping the session-migrate CLI.

The server exposes a small JSON API and serves a dependency-free static
single-page application. Every operation is executed by invoking the real
``session_migrate`` CLI in a subprocess (argument list, never a shell), so
the graphical dashboard behaves exactly like the terminal tool: the source
session is never modified and no overwrite/force mode is invented here.

Security model (desktop app, not a public web service):

* binds to ``127.0.0.1`` by default and refuses non-loopback ``Host``
  headers, which blocks DNS-rebinding style attacks;
* rejects cross-origin ``Origin`` headers on API calls (CSRF protection);
* serves only files inside the bundled ``static`` directory;
* validates every format against the eighteen supported agent formats.
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import os
import platform
import subprocess
import sys
import threading
import time
import webbrowser
from collections import OrderedDict, deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from session_migrate import __version__
from session_migrate.catalog import Catalog, default_catalog_path
from session_migrate.conversion import load_session
from session_migrate.errors import SessionMigrateError
from session_migrate.formats import antigravity
from session_migrate.model import AgentFormat, EventKind, Role, TargetFormat

STATIC_DIR = Path(__file__).resolve().parent / "static"
_SRC_DIR = Path(__file__).resolve().parents[2]
MAX_BODY_BYTES = 1_048_576
DEFAULT_TIMEOUT_SECONDS = 300

FORMAT_LABELS: dict[str, str] = {
    "claude": "Claude Code",
    "codex": "Codex",
    "pi": "Pi",
    "omp": "Oh My Pi",
    "opencode": "OpenCode",
    "copilot": "GitHub Copilot CLI",
    "antigravity": "Antigravity",
    "cursor": "Cursor Agent",
    "vibe": "Mistral Vibe",
    "muse": "Muse Code",
    "qwen": "Qwen Code",
    "kimi": "Kimi Code",
    "grok": "Grok",
    "kilo": "Kilo Code",
    "openhands": "OpenHands",
    "hermes": "Hermes Agent",
    "mastracode": "MastraCode",
    "devin": "Devin",
}

FORMAT_LOGOS: dict[str, str] = {
    "claude": "claude-code.svg",
    "codex": "codex.svg",
    "pi": "pi.svg",
    "omp": "oh-my-pi.svg",
    "opencode": "opencode.svg",
    "copilot": "copilot.svg",
    "antigravity": "antigravity.svg",
    "cursor": "cursor.svg",
    "vibe": "mistral-vibe.svg",
    "muse": "muse.svg",
    "qwen": "qwen-code.svg",
    "kimi": "kimi-code.svg",
    "grok": "grok.svg",
    "kilo": "kilo-code.svg",
    "openhands": "openhands.svg",
    "hermes": "hermes-agent.png",
    "mastracode": "mastracode.svg",
    "devin": "devin.png",
}

FORMAT_NOTES: dict[str, str] = {
    "antigravity": "Reads the Desktop app store too; importing targets the CLI.",
    "cursor": "Experimental, text-only, pinned to one exact Cursor build.",
    "opencode": "Import uses the official CLI; --home is not supported.",
    "kilo": "Import uses the official CLI; --home is not supported.",
    "claude": "Historical default partner of Codex for transfer.",
    "codex": "Historical default partner of Claude for transfer.",
}

_AGENT_VALUES = {fmt.value for fmt in AgentFormat}
_TARGET_VALUES = {fmt.value for fmt in TargetFormat}
_HOME_UNSUPPORTED = {"opencode", "kilo"}

_HISTORY: deque[dict[str, Any]] = deque(maxlen=100)
_HISTORY_LOCK = threading.Lock()
_HISTORY_COUNTER = 0

# Long-running CLI operations (catalog refresh) run as background jobs so the
# browser can poll a live log instead of hitting the HTTP timeout.
_MAX_JOB_LOG_LINES = 800
_MAX_JOBS = 20
_JOBS: dict[str, dict[str, Any]] = {}
_JOBS_LOCK = threading.Lock()
_JOB_COUNTER = 0

# Bounded cache of conversation previews, keyed by path, mtime, size, and mode.
_PREVIEW_CACHE: OrderedDict[tuple[str, int, int, bool], dict[str, Any]] = OrderedDict()
_PREVIEW_CACHE_LOCK = threading.Lock()
_PREVIEW_CACHE_SIZE = 8


def _record_history(op: str, ok: bool, summary: str) -> dict[str, Any]:
    global _HISTORY_COUNTER
    with _HISTORY_LOCK:
        _HISTORY_COUNTER += 1
        entry = {
            "id": _HISTORY_COUNTER,
            "time": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "op": op,
            "ok": ok,
            "summary": summary,
        }
        _HISTORY.append(entry)
        return entry


def _antigravity_variants() -> list[dict[str, Any]]:
    """Two selectable Antigravity sections: CLI and Desktop stores.

    Desktop is a read-only source (its picker/search indexes have no
    validated writer), so only the CLI variant is offered as a target.
    """

    logo = _logo("antigravity")
    return [
        {
            "id": "antigravity-cli",
            "label": "Antigravity CLI",
            "format": "antigravity",
            "root": str(antigravity.app_data_home()),
            "source": True,
            "target": True,
            "logo": logo,
        },
        {
            "id": "antigravity-desktop",
            "label": "Antigravity Desktop",
            "format": "antigravity",
            "root": str(antigravity.desktop_data_home()),
            "source": True,
            "target": False,
            "logo": logo,
        },
    ]


def _logo(format_id: str) -> str:
    filename = FORMAT_LOGOS.get(format_id)
    return f"/static/logos/{filename}" if filename else ""


def format_catalog() -> list[dict[str, Any]]:
    """Return the eighteen supported formats with display metadata."""
    formats = [
        {
            "id": value,
            "label": FORMAT_LABELS.get(value, value),
            "source": value in _AGENT_VALUES,
            "target": value in _TARGET_VALUES,
            "note": FORMAT_NOTES.get(value, ""),
            "logo": _logo(value),
            "variants": _antigravity_variants() if value == "antigravity" else [],
        }
        for value in FORMAT_LABELS
    ]
    for entry in formats:
        if not entry["variants"]:
            entry["variants"] = [
                {
                    "id": entry["id"],
                    "label": entry["label"],
                    "format": entry["id"],
                    "root": None,
                    "source": entry["source"],
                    "target": entry["target"],
                    "logo": entry["logo"],
                }
            ]
    return formats


class ApiError(Exception):
    def __init__(self, status: int, message: str, detail: str = "") -> None:
        super().__init__(message)
        self.status = status
        self.message = message
        self.detail = detail


def _cli_env() -> dict[str, str]:
    env = dict(os.environ)
    existing = env.get("PYTHONPATH", "")
    parts = [str(_SRC_DIR)] + ([existing] if existing else [])
    env["PYTHONPATH"] = os.pathsep.join(parts)
    return env


def run_cli(
    args: list[str],
    *,
    catalog_path: str | None = None,
    timeout: int = DEFAULT_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Run the real CLI in a subprocess and normalise its output.

    Returns a dict with ``exit_code``, parsed JSON ``data`` when the CLI
    printed JSON, raw ``stdout``/``stderr`` text, and the ``command`` argv
    (without the interpreter prefix) for display in the activity log.
    """
    cmd: list[str] = [sys.executable, "-m", "session_migrate"]
    if catalog_path:
        cmd += ["--catalog", str(Path(catalog_path).expanduser())]
    cmd += list(args)
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=max(5, int(timeout)),
            env=_cli_env(),
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise ApiError(504, "The operation timed out.", str(exc)) from exc
    except OSError as exc:
        raise ApiError(500, "Could not start the session-migrate engine.", str(exc)) from exc
    data: Any = None
    stdout = proc.stdout.strip()
    if stdout:
        try:
            data = json.loads(stdout)
        except json.JSONDecodeError:
            data = None
    return {
        "exit_code": proc.returncode,
        "data": data,
        "stdout": proc.stdout,
        "stderr": proc.stderr,
        "command": cmd[3:],
    }


def _preview_messages(session: Any, *, full: bool) -> dict[str, Any]:
    """Bounded user/assistant text for the conversation preview.

    Thinking, tool payloads, and system context are never included, so the
    preview cannot leak private reasoning or privileged instructions.
    """

    messages = []
    for event in session.events:
        if event.kind != EventKind.MESSAGE or event.role not in {Role.USER, Role.ASSISTANT}:
            continue
        text = (event.text or "").strip()
        if text:
            messages.append({"role": event.role.value, "text": text, "timestamp": event.timestamp})
    total = len(messages)
    limit = 200 if full else 3
    per_message = 4000 if full else 280
    max_chars = 60_000 if full else 800
    kept: list[dict[str, Any]] = []
    used = 0
    for message in messages[:limit]:
        room = max_chars - used
        if room <= 0:
            break
        text = message["text"]
        truncated = len(text) > per_message
        text = text[:per_message]
        if len(text) > room:
            text = text[:room]
            truncated = True
        if not text:
            break
        used += len(text)
        kept.append({**message, "text": text, "truncated": truncated})
    return {
        "messages": kept,
        "total_messages": total,
        "truncated": len(kept) < total or any(m["truncated"] for m in kept),
    }


def preview_session(body: dict[str, Any]) -> dict[str, Any]:
    """On-demand conversation preview for one catalog entry (read-only)."""

    catalog_id = str(body.get("catalog_id") or "").strip()
    if not catalog_id:
        raise ApiError(400, "A catalog ID is required.")
    full = bool(body.get("full"))
    catalog_file = Path(_catalog_path(body) or default_catalog_path()).expanduser()
    with Catalog(catalog_file) as catalog:
        try:
            entry = catalog.get_session(catalog_id, include_paths=True)
        except SessionMigrateError as exc:
            raise ApiError(422, str(exc)) from exc
        try:
            source = catalog.session_source_for_transfer(catalog_id)
        except SessionMigrateError as exc:
            # Corrupt or otherwise non-transferable rows are normal in a live
            # catalog; the page shows the reason instead of a failed request.
            return {
                "ok": True,
                "supported": False,
                "title": entry.title,
                "reason": str(exc),
            }
    if source.path is None:
        return {
            "ok": True,
            "supported": False,
            "title": entry.title,
            "reason": "This harness keeps sessions in a shared database; "
            "inline preview is not supported for it yet.",
        }
    try:
        info = source.path.stat()
    except OSError:
        # A stale catalog row (deleted or moved file) is normal in a live
        # catalog; answer softly so the page shows a reason instead of a
        # failed request.
        return {
            "ok": True,
            "supported": False,
            "title": entry.title,
            "reason": "The session file is no longer available; refresh the catalog.",
        }
    key = (str(source.path), info.st_mtime_ns, info.st_size, full)
    with _PREVIEW_CACHE_LOCK:
        cached = _PREVIEW_CACHE.get(key)
        if cached is not None:
            _PREVIEW_CACHE.move_to_end(key)
    if cached is None:
        try:
            session = load_session(source.path, source.format)
        except SessionMigrateError as exc:
            return {
                "ok": True,
                "supported": False,
                "title": entry.title,
                "reason": f"Could not read the session: {exc}",
            }
        cached = _preview_messages(session, full=full)
        cached.update(
            {
                "title": session.title or entry.title,
                "session_id": session.session_id,
                "started_at": session.started_at,
                "cwd": str(session.cwd) if session.cwd else None,
            }
        )
        with _PREVIEW_CACHE_LOCK:
            _PREVIEW_CACHE[key] = cached
            while len(_PREVIEW_CACHE) > _PREVIEW_CACHE_SIZE:
                _PREVIEW_CACHE.popitem(last=False)
    return {"ok": True, "supported": True, **cached}


def _job_snapshot(job: dict[str, Any]) -> dict[str, Any]:
    with _JOBS_LOCK:
        return {
            "id": job["id"],
            "status": job["status"],
            "command": job["command"],
            "lines": list(job["lines"]),
            "exit_code": job["exit_code"],
            "data": job["data"],
            "error": job["error"],
        }


def get_job(job_id: str) -> dict[str, Any]:
    with _JOBS_LOCK:
        job = _JOBS.get(job_id)
    if job is None:
        raise ApiError(404, "Unknown job.")
    return _job_snapshot(job)


def start_cli_job(args: list[str], *, catalog_path: str | None = None) -> dict[str, Any]:
    """Run the CLI in the background, streaming stderr progress lines.

    The returned snapshot can be polled through :func:`get_job` until the
    status is ``done`` or ``error``. Long catalog refreshes no longer hit
    the HTTP timeout, and the browser can show how many files were read.
    """
    global _JOB_COUNTER
    cmd: list[str] = [sys.executable, "-m", "session_migrate"]
    if catalog_path:
        cmd += ["--catalog", str(Path(catalog_path).expanduser())]
    cmd += list(args)
    with _JOBS_LOCK:
        _JOB_COUNTER += 1
        job_id = f"job-{_JOB_COUNTER}"
        job: dict[str, Any] = {
            "id": job_id,
            "status": "running",
            "command": cmd[3:],
            "lines": [],
            "exit_code": None,
            "data": None,
            "error": None,
        }
        _JOBS[job_id] = job
        while len(_JOBS) > _MAX_JOBS:
            _JOBS.pop(next(iter(_JOBS)))

    def append(line: str) -> None:
        with _JOBS_LOCK:
            lines = job["lines"]
            lines.append(line.rstrip())
            del lines[:-_MAX_JOB_LOG_LINES]

    def worker() -> None:
        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=_cli_env(),
            )
        except OSError as exc:
            with _JOBS_LOCK:
                job["status"] = "error"
                job["error"] = f"Could not start the session-migrate engine: {exc}"
            return
        assert proc.stderr is not None and proc.stdout is not None
        for line in proc.stderr:
            append(line)
        stdout = proc.stdout.read()
        proc.wait()
        data: Any = None
        if stdout.strip():
            try:
                data = json.loads(stdout)
            except json.JSONDecodeError:
                data = None
        with _JOBS_LOCK:
            job["exit_code"] = proc.returncode
            job["data"] = data
            if proc.returncode in {0, 2} and data is not None:
                job["status"] = "done"
            else:
                job["status"] = "error"
                job["error"] = _clean_error(
                    "\n".join(job["lines"]), "The engine reported an error."
                )

    threading.Thread(target=worker, name=f"smigrate-{job_id}", daemon=True).start()
    return _job_snapshot(job)


def _clean_error(stderr: str, fallback: str) -> str:
    for line in (stderr or "").splitlines():
        line = line.strip()
        if line.startswith("session-migrate: error:"):
            return line.removeprefix("session-migrate: error:").strip()
    text = (stderr or fallback).strip()
    return text.splitlines()[0] if text else fallback


def _require_path(body: dict[str, Any], field: str, *, must_exist: bool = True) -> Path:
    raw = str(body.get(field) or "").strip()
    if not raw:
        raise ApiError(400, f"A value for '{field}' is required.")
    path = Path(raw).expanduser()
    if must_exist and not path.exists():
        raise ApiError(400, f"That path does not exist: {raw}")
    return path


def _optional_path(body: dict[str, Any], field: str) -> str | None:
    raw = str(body.get(field) or "").strip()
    return str(Path(raw).expanduser()) if raw else None


def _validate_format(value: Any, allowed: set[str], field: str) -> str | None:
    if value in (None, "", "auto"):
        return None
    value = str(value)
    if value not in allowed:
        raise ApiError(400, f"Unsupported value for '{field}': {value}")
    return value


def _conversion_args(body: dict[str, Any], *, include_format: bool = True) -> list[str]:
    args: list[str] = []
    if include_format:
        fmt = _validate_format(body.get("format"), _AGENT_VALUES, "format")
        if fmt:
            args += ["--format", fmt]
    for field, flag in (
        ("session_id", "--session-id"),
        ("cwd", "--cwd"),
        ("target_cli_version", "--target-cli-version"),
        ("target_cli", "--target-cli"),
        ("model_provider", "--model-provider"),
        ("model", "--model"),
    ):
        raw = str(body.get(field) or "").strip()
        if raw:
            value = str(Path(raw).expanduser()) if flag in {"--cwd", "--target-cli"} else raw
            args += [flag, value]
    return args


def _finish(op: str, result: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    ok = result["exit_code"] == 0
    data = result["data"]
    summary = ""
    if isinstance(data, dict):
        summary = str(data.get("session_id") or data.get("source_format") or "")
    _record_history(op, ok, summary or op)
    if not ok:
        message = _clean_error(result["stderr"], "The engine reported an error.")
        raise ApiError(422, message, result["stderr"].strip())
    return 200, {"ok": True, "exit_code": 0, "data": data, "command": result["command"]}


def _catalog_path(body: dict[str, Any]) -> str | None:
    return _optional_path(body, "catalog_path")


def _catalog_query_args(body: dict[str, Any]) -> list[str]:
    args: list[str] = []
    fmt = _validate_format(body.get("format"), _AGENT_VALUES, "format")
    if fmt:
        args += ["--format", fmt]
    for field, flag in (
        ("roots", "--root"),
        ("status", "--status"),
        ("kind", "--kind"),
        ("lifecycle", "--lifecycle"),
        ("since", "--since"),
        ("until", "--until"),
    ):
        raw = body.get(field)
        values = raw if isinstance(raw, list) else [raw] if raw else []
        for value in values:
            if str(value).strip():
                args += [flag, str(value).strip()]
    if body.get("include_missing"):
        args.append("--include-missing")
    if body.get("include_paths"):
        args.append("--include-paths")
    try:
        limit = int(body.get("limit") or 50)
    except (TypeError, ValueError):
        raise ApiError(400, "Limit must be a whole number.") from None
    if limit < 1 or limit > 10_000:
        raise ApiError(400, "Limit must be between 1 and 10000.")
    args += ["--limit", str(limit)]
    try:
        offset = int(body.get("offset") or 0)
    except (TypeError, ValueError):
        raise ApiError(400, "Offset must be a whole number.") from None
    if offset < 0:
        raise ApiError(400, "Offset cannot be negative.")
    args += ["--offset", str(offset)]
    return args


_PICKER_SCRIPT = """
import sys, tkinter
from tkinter import filedialog
kind = sys.argv[1]
title = sys.argv[2] if len(sys.argv) > 2 else "Select"
root = tkinter.Tk()
root.withdraw()
root.attributes("-topmost", True)
if kind == "directory":
    result = filedialog.askdirectory(title=title)
elif kind == "save-file":
    result = filedialog.asksaveasfilename(title=title)
else:
    result = filedialog.askopenfilename(title=title)
root.destroy()
print(result or "")
""".strip()


def _pick_native(kind: str, title: str) -> str:
    if kind not in {"file", "directory", "save-file"}:
        raise ApiError(400, "Unknown picker kind.")
    try:
        proc = subprocess.run(
            [sys.executable, "-c", _PICKER_SCRIPT, kind, title],
            capture_output=True,
            text=True,
            timeout=600,
            check=False,
        )
    except OSError as exc:
        raise ApiError(
            501, "Native file picker is unavailable here; paste the path instead.", str(exc)
        ) from exc
    if proc.returncode != 0:
        raise ApiError(
            501,
            "Native file picker is unavailable here; paste the path instead.",
            proc.stderr.strip(),
        )
    return proc.stdout.strip()


class DashboardHandler(BaseHTTPRequestHandler):
    server_version = "SessionMigrateGUI/1.0"
    timeout_value = DEFAULT_TIMEOUT_SECONDS

    # -- plumbing ---------------------------------------------------------
    def log_message(self, fmt: str, *args: Any) -> None:  # noqa: A003 - stdlib name
        sys.stderr.write(f"[gui] {self.address_string()} - {fmt % args}\n")

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self'; "
            "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'",
        )
        self.end_headers()
        self.wfile.write(body)

    def _send_file(self, path: Path) -> None:
        resolved = path.resolve()
        if STATIC_DIR.resolve() not in resolved.parents and resolved != STATIC_DIR.resolve():
            raise ApiError(404, "Not found.")
        if not resolved.is_file():
            raise ApiError(404, "Not found.")
        body = resolved.read_bytes()
        mime = mimetypes.guess_type(resolved.name)[0] or "application/octet-stream"
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self'; "
            "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'",
        )
        self.end_headers()
        self.wfile.write(body)

    def _is_loopback_host(self) -> bool:
        host = (self.headers.get("Host") or "").strip().lower()
        hostname = host.rsplit("@", 1)[-1]
        if hostname.startswith("["):
            hostname = hostname[1:].split("]", 1)[0]
        else:
            hostname = hostname.split(":", 1)[0]
        return hostname in {"127.0.0.1", "localhost", "::1"}

    def _check_origin(self) -> None:
        if not self._is_loopback_host():
            raise ApiError(403, "This dashboard only accepts local connections.")
        origin = (self.headers.get("Origin") or "").strip()
        if origin:
            parsed = urlparse(origin)
            if parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
                raise ApiError(403, "Cross-origin requests are not allowed.")

    def _read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        if length < 0 or length > MAX_BODY_BYTES:
            raise ApiError(400, "Request body is too large.")
        raw = self.rfile.read(length) if length else b"{}"
        if not raw.strip():
            return {}
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ApiError(400, "Request body must be valid JSON.") from exc
        if not isinstance(parsed, dict):
            raise ApiError(400, "Request body must be a JSON object.")
        return parsed

    def _handle(self, write: bool) -> None:
        try:
            if write:
                self._check_origin()
            parsed = urlparse(self.path)
            path = parsed.path
            if write:
                self._handle_api_post(path)
            elif path.startswith("/api/"):
                self._handle_api_get(path, parse_qs(parsed.query))
            elif path in {"/", "/index.html"}:
                self._send_file(STATIC_DIR / "index.html")
            elif path.startswith("/static/"):
                self._send_file(STATIC_DIR / path[len("/static/") :])
            elif path == "/favicon.svg":
                self._send_file(STATIC_DIR / "favicon.svg")
            else:
                raise ApiError(404, "Not found.")
        except ApiError as exc:
            payload: dict[str, Any] = {"ok": False, "error": exc.message}
            if exc.detail:
                payload["detail"] = exc.detail
            self._send_json(exc.status, payload)
        except BrokenPipeError:
            pass
        except Exception as exc:  # never leak a stack trace to the page
            self._send_json(
                500, {"ok": False, "error": "Unexpected server error.", "detail": str(exc)}
            )

    def do_GET(self) -> None:  # noqa: N802 - stdlib API
        self._handle(write=False)

    def do_POST(self) -> None:  # noqa: N802 - stdlib API
        self._handle(write=True)

    # -- GET endpoints ------------------------------------------------------
    def _handle_api_get(self, path: str, query: dict[str, list[str]]) -> None:
        if path == "/api/health":
            self._send_json(
                200,
                {
                    "ok": True,
                    "version": __version__,
                    "python": sys.version.split()[0],
                    "platform": platform.platform(),
                    "formats": format_catalog(),
                    "catalog_default": str(default_catalog_path()),
                },
            )
            return
        if path == "/api/formats":
            self._send_json(200, {"ok": True, "formats": format_catalog()})
            return
        if path == "/api/history":
            with _HISTORY_LOCK:
                items = list(_HISTORY)
            self._send_json(200, {"ok": True, "history": items})
            return
        if path.startswith("/api/jobs/"):
            job_id = path.removeprefix("/api/jobs/").strip("/")
            self._send_json(200, {"ok": True, "job": get_job(job_id)})
            return
        raise ApiError(404, "Unknown API route.")

    # -- POST endpoints -----------------------------------------------------
    def _handle_api_post(self, path: str) -> None:
        body = self._read_json()
        timeout = self.timeout_value

        if path == "/api/inspect":
            source = _require_path(body, "path")
            args = ["inspect", str(source)]
            fmt = _validate_format(body.get("format"), _AGENT_VALUES, "format")
            if fmt:
                args += ["--format", fmt]
            args.append("--json")
            status, payload = _finish("Inspect", run_cli(args, timeout=timeout))
            self._send_json(status, payload)
            return

        if path == "/api/convert":
            source = _require_path(body, "path")
            to = _validate_format(body.get("to"), _TARGET_VALUES, "to")
            if not to:
                raise ApiError(400, "Choose a target format.")
            output = _require_path(body, "output", must_exist=False)
            if output.exists() and output.is_dir():
                raise ApiError(400, "Output must be a file path, not a directory.")
            output.parent.mkdir(parents=True, exist_ok=True)
            args = ["convert", str(source), "--to", to, "--output", str(output)]
            args += _conversion_args(body)
            status, payload = _finish("Convert", run_cli(args, timeout=timeout))
            self._send_json(status, payload)
            return

        if path == "/api/import":
            source = _require_path(body, "path")
            to = _validate_format(body.get("to"), _TARGET_VALUES, "to")
            if not to:
                raise ApiError(400, "Choose a target format.")
            home = _optional_path(body, "home")
            if home and to in _HOME_UNSUPPORTED:
                raise ApiError(
                    400,
                    f"{FORMAT_LABELS.get(to, to)} import uses its official CLI and does "
                    "not accept a home path. Clear the home field.",
                )
            args = ["import", str(source), "--to", to]
            if home:
                args += ["--home", home]
            if body.get("dry_run"):
                args.append("--dry-run")
            args += _conversion_args(body)
            status, payload = _finish("Import", run_cli(args, timeout=timeout))
            self._send_json(status, payload)
            return

        if path == "/api/transfer":
            self._transfer(body, timeout)
            return

        if path == "/api/catalog/refresh":
            args = ["catalog", "refresh"]
            discover = _optional_path(body, "discover_under")
            if discover:
                args += ["--discover-under", discover]
            for fmt in sorted(_AGENT_VALUES):
                root = _optional_path(body, f"{fmt}_root")
                if root:
                    args += [f"--{fmt}-root", root]
            if body.get("no_auto_roots"):
                args.append("--no-auto-roots")
            if body.get("validate"):
                args.append("--validate")
            args.append("--json")
            if body.get("stream"):
                # Background job with a live progress log: a full scan of a
                # large Antigravity Desktop store can exceed any HTTP timeout.
                args.append("--progress")
                job = start_cli_job(args, catalog_path=_catalog_path(body))
                self._send_json(200, {"ok": True, "job": job})
                return
            result = run_cli(args, catalog_path=_catalog_path(body), timeout=timeout)
            # refresh exits 2 when some roots had errors but still prints JSON
            if result["exit_code"] not in {0, 2} or result["data"] is None:
                message = _clean_error(result["stderr"], "Catalog refresh failed.")
                _record_history("Catalog refresh", False, message)
                raise ApiError(422, message, result["stderr"].strip())
            _record_history("Catalog refresh", result["exit_code"] == 0, "refresh")
            self._send_json(
                200,
                {
                    "ok": True,
                    "data": result["data"],
                    "command": result["command"],
                    "root_errors": (result["data"] or {}).get("root_errors", 0),
                },
            )
            return

        if path in {"/api/catalog/list", "/api/catalog/search"}:
            args = ["catalog", "list"] if path.endswith("list") else ["catalog", "search"]
            if path.endswith("search"):
                query = str(body.get("query") or "").strip()
                if not query:
                    raise ApiError(400, "Enter a search query.")
                args.append(query)
            args += _catalog_query_args(body)
            args.append("--json")
            result = run_cli(args, catalog_path=_catalog_path(body), timeout=timeout)
            if result["data"] is None:
                message = _clean_error(result["stderr"], "Catalog query failed.")
                raise ApiError(422, message, result["stderr"].strip())
            _record_history(
                "Catalog list" if path.endswith("list") else "Catalog search",
                True,
                str(len(result["data"])) + " results",
            )
            self._send_json(200, {"ok": True, "data": result["data"], "command": result["command"]})
            return

        if path == "/api/catalog/show":
            catalog_id = str(body.get("catalog_id") or "").strip()
            if not catalog_id:
                raise ApiError(400, "A catalog ID is required.")
            args = ["catalog", "show", catalog_id, "--json"]
            if body.get("include_paths"):
                args.append("--include-paths")
            result = run_cli(args, catalog_path=_catalog_path(body), timeout=timeout)
            if result["data"] is None:
                message = _clean_error(result["stderr"], "Catalog entry not found.")
                raise ApiError(422, message, result["stderr"].strip())
            self._send_json(200, {"ok": True, "data": result["data"], "command": result["command"]})
            return

        if path == "/api/catalog/roots":
            self._catalog_roots(body, timeout)
            return

        if path == "/api/preview":
            self._send_json(200, preview_session(body))
            return

        if path == "/api/pick":
            kind = str(body.get("kind") or "file")
            title = str(body.get("title") or "Select")[:120]
            selected = _pick_native(kind, title)
            self._send_json(200, {"ok": True, "path": selected})
            return

        if path == "/api/history/clear":
            with _HISTORY_LOCK:
                _HISTORY.clear()
            self._send_json(200, {"ok": True})
            return

        raise ApiError(404, "Unknown API route.")

    def _transfer(self, body: dict[str, Any], timeout: int) -> None:
        mode = str(body.get("mode") or "catalog_id")
        to = _validate_format(body.get("to"), _TARGET_VALUES, "to")
        args = ["transfer"]
        catalog_path = _catalog_path(body)
        if mode == "catalog_id":
            catalog_id = str(body.get("catalog_id") or "").strip()
            if not catalog_id:
                raise ApiError(400, "Paste a catalog ID from the Catalog page.")
            args += ["--catalog-id", catalog_id]
        elif mode == "title":
            title = str(body.get("title") or "").strip()
            if not title:
                raise ApiError(400, "Enter the exact session title to transfer.")
            args += ["--title", title]
            from_fmt = _validate_format(body.get("from"), _AGENT_VALUES, "from")
            if from_fmt:
                args += ["--from", from_fmt]
        elif mode == "source_id":
            source_id = str(body.get("source_id") or "").strip()
            from_fmt = _validate_format(body.get("from"), _AGENT_VALUES, "from")
            if not source_id:
                raise ApiError(400, "Enter the native source session ID.")
            if not from_fmt:
                raise ApiError(400, "Choose the source format.")
            args += [source_id, "--from", from_fmt]
        else:
            raise ApiError(400, "Unknown transfer mode.")
        if to:
            args += ["--to", to]
        elif mode == "source_id" and body.get("from") not in {"claude", "codex"}:
            raise ApiError(400, "Choose a target format.")
        for field, flag in (
            ("source_home", "--source-home"),
            ("source_cwd", "--source-cwd"),
            ("source_cli", "--source-cli"),
            ("home", "--home"),
        ):
            value = _optional_path(body, field)
            if value:
                args += [flag, value]
        if body.get("dry_run"):
            args.append("--dry-run")
        args += _conversion_args(body, include_format=False)
        status, payload = _finish(
            "Transfer", run_cli(args, catalog_path=catalog_path, timeout=timeout)
        )
        self._send_json(status, payload)

    def _catalog_roots(self, body: dict[str, Any], timeout: int) -> None:
        action = str(body.get("action") or "list")
        catalog_path = _catalog_path(body)
        if action == "list":
            args = ["catalog", "roots", "list", "--json"]
            result = run_cli(args, catalog_path=catalog_path, timeout=timeout)
            if result["data"] is None:
                message = _clean_error(result["stderr"], "Could not list roots.")
                raise ApiError(422, message, result["stderr"].strip())
            self._send_json(200, {"ok": True, "data": result["data"]})
            return
        if action == "add":
            root_path = _require_path(body, "path", must_exist=False)
            fmt = _validate_format(body.get("format"), _AGENT_VALUES, "format")
            if not fmt:
                raise ApiError(400, "Choose the root format.")
            args = ["catalog", "roots", "add", str(root_path), "--format", fmt, "--json"]
            result = run_cli(args, catalog_path=catalog_path, timeout=timeout)
            if result["exit_code"] != 0:
                message = _clean_error(result["stderr"], "Could not add the root.")
                raise ApiError(422, message, result["stderr"].strip())
            _record_history("Add root", True, fmt)
            self._send_json(200, {"ok": True, "data": result["data"]})
            return
        if action == "remove":
            try:
                root_id = int(body.get("root_id"))
            except (TypeError, ValueError):
                raise ApiError(400, "A numeric root ID is required.") from None
            args = ["catalog", "roots", "remove", str(root_id)]
            result = run_cli(args, catalog_path=catalog_path, timeout=timeout)
            if result["exit_code"] != 0:
                message = _clean_error(result["stderr"], "Could not remove the root.")
                raise ApiError(422, message, result["stderr"].strip())
            _record_history("Remove root", True, str(root_id))
            self._send_json(200, {"ok": True, "data": result["data"], "stdout": result["stdout"]})
            return
        raise ApiError(400, "Unknown roots action.")


def create_server(host: str = "127.0.0.1", port: int = 8765) -> ThreadingHTTPServer:
    """Create (but do not start) the dashboard HTTP server."""
    return ThreadingHTTPServer((host, int(port)), DashboardHandler)


def _create_on_available_port(host: str, preferred: int) -> tuple[ThreadingHTTPServer, int]:
    """Bind the real server, walking upward from ``preferred`` if busy."""
    if preferred == 0:
        server = ThreadingHTTPServer((host, 0), DashboardHandler)
        return server, int(server.server_address[1])
    last_error: OSError | None = None
    for candidate in range(preferred, preferred + 20):
        try:
            return ThreadingHTTPServer((host, candidate), DashboardHandler), candidate
        except OSError as exc:
            last_error = exc
            continue
    raise OSError(f"No free port found near {preferred}.") from last_error


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="session-migrate-gui",
        description="Graphical dashboard for session-migrate (local, loopback only).",
    )
    parser.add_argument("--host", default="127.0.0.1", help="bind host (default loopback)")
    parser.add_argument("--port", type=int, default=8765, help="preferred port (default 8765)")
    parser.add_argument("--no-browser", action="store_true", help="do not open a browser tab")
    parser.add_argument(
        "--timeout",
        type=int,
        default=DEFAULT_TIMEOUT_SECONDS,
        help="per-operation timeout in seconds (default 300)",
    )
    args = parser.parse_args(argv)
    if args.host not in {"127.0.0.1", "localhost", "::1"}:
        parser.error("--host must be a loopback address; the dashboard is a local app.")
    DashboardHandler.timeout_value = args.timeout
    server, port = _create_on_available_port(args.host, args.port)
    url = f"http://127.0.0.1:{port}/"
    print("Session Migrate Console (Badgertronics fork of xhluca/session-migrate)")
    print(f"  Dashboard : {url}")
    print(f"  Engine    : session-migrate {__version__} via CLI subprocess")
    print("  Press Ctrl+C to stop. The dashboard only listens on this machine.")
    if not args.no_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
