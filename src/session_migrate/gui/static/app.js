/* Session Migrate Console — frontend logic (no build step, no dependencies). */
"use strict";

const $ = (id) => document.getElementById(id);
const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));

const PAGE_META = {
  overview: ["Transfer a session", "Pick your harness, choose a session, pick the destination — then transfer."],
  inspect: ["Inspect", "Confirm a transcript’s format and structure before you move it."],
  convert: ["Convert", "Write a standalone target file plus a content-free manifest."],
  import: ["Import", "Install a converted session into the target tool’s native store."],
  transfer: ["Transfer", "Find a session by catalog ID, title, or native ID — then import it."],
  catalog: ["Catalog", "Every discovered session across your agent homes, searchable."],
  formats: ["Formats", "Eighteen supported harnesses, each readable and writable."],
  activity: ["Activity", "A local record of everything you ran from this console."],
};

const FALLBACK_FORMATS = [
  ["claude", "Claude Code"], ["codex", "Codex"], ["pi", "Pi"], ["omp", "Oh My Pi"],
  ["opencode", "OpenCode"], ["copilot", "GitHub Copilot CLI"],
  ["antigravity", "Antigravity"], ["cursor", "Cursor Agent"], ["vibe", "Mistral Vibe"],
  ["muse", "Muse Code"], ["qwen", "Qwen Code"], ["kimi", "Kimi Code"], ["grok", "Grok"],
  ["kilo", "Kilo Code"], ["openhands", "OpenHands"], ["hermes", "Hermes Agent"],
  ["mastracode", "MastraCode"], ["devin", "Devin"],
].map(([id, label]) => ({ id, label, source: true, target: true, note: "" }));

const SELECT_CONFIG = {
  "inspect-format": { list: "source", empty: "Auto-detect", value: "" },
  "convert-format": { list: "source", empty: "Auto-detect", value: "" },
  "convert-to": { list: "target", empty: null, value: "codex" },
  "import-format": { list: "source", empty: "Auto-detect", value: "" },
  "import-to": { list: "target", empty: null, value: "codex" },
  "transfer-from": { list: "source", empty: null, value: "claude" },
  "transfer-to": { list: "target", empty: null, value: "codex" },
  "root-format": { list: "source", empty: null, value: "claude" },
};

/* A format can expose several selectable entries ("variants") - Antigravity
   has a CLI store and a Desktop store. Non-split formats have exactly one
   variant whose id equals the engine format id. */
let variantById = new Map();

function rebuildVariantIndex() {
  variantById = new Map();
  for (const f of formatsCache) {
    const variants = Array.isArray(f.variants) && f.variants.length
      ? f.variants
      : [{ id: f.id, label: f.label, format: f.id, root: null, source: f.source, target: f.target }];
    for (const v of variants) variantById.set(v.id, v);
  }
}

function variant(id) {
  return variantById.get(id) || {
    id, label: fmtLabel(id), format: id, root: null, source: true, target: true, logo: "",
  };
}

const sourceChoices = () => [...variantById.values()].filter((v) => v.source);
const targetChoices = () => [...variantById.values()].filter((v) => v.target);

let formatsCache = FALLBACK_FORMATS.slice();
let transferMode = "catalog_id";
let catalogEntries = [];
let currentEntry = null;
let lastFocus = null;

function esc(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;").replaceAll("'", "&#39;");
}

function fmtLabel(id) {
  const found = formatsCache.find((f) => f.id === id);
  return found ? `${found.label} (${found.id})` : String(id || "—");
}

function logoFor(id) {
  const found = formatsCache.find((f) => f.id === id);
  return (found && found.logo) || "/favicon.svg";
}

function shortId(value) {
  const text = String(value ?? "");
  return text.length > 22 ? `${text.slice(0, 10)}…${text.slice(-6)}` : text;
}

function numberFmt(value) {
  const n = Number(value);
  return Number.isFinite(n) ? new Intl.NumberFormat().format(n) : "—";
}

/* ---------------- toasts ---------------- */
function toast(message, kind = "ok") {
  const box = $("toasts");
  const el = document.createElement("div");
  el.className = `toast${kind === "error" ? " is-error" : kind === "warn" ? " is-warn" : ""}`;
  const icon = kind === "ok" ? "i-check-circle" : "i-alert";
  el.innerHTML = `<svg class="icon" aria-hidden="true"><use href="#${icon}"/></svg>` +
    `<span>${esc(message)}</span>`;
  box.appendChild(el);
  window.setTimeout(() => el.remove(), 5200);
}

async function copyText(text, label = "Copied to clipboard") {
  const value = String(text ?? "");
  if (!value) { toast("Nothing to copy.", "warn"); return; }
  try {
    await navigator.clipboard.writeText(value);
  } catch {
    const area = document.createElement("textarea");
    area.value = value;
    area.style.position = "fixed"; area.style.opacity = "0";
    document.body.appendChild(area);
    area.select();
    document.execCommand("copy");
    area.remove();
  }
  toast(label);
}

/* ---------------- history (localStorage) ---------------- */
const HISTORY_KEY = "sessionMigrateConsole.history.v1";
function loadHistory() {
  try {
    const parsed = JSON.parse(localStorage.getItem(HISTORY_KEY) || "[]");
    return Array.isArray(parsed) ? parsed : [];
  } catch { return []; }
}
function saveHistory(items) {
  try { localStorage.setItem(HISTORY_KEY, JSON.stringify(items.slice(0, 50))); } catch { /* private mode */ }
}
function addHistory(op, ok, summary, detail = "") {
  const items = loadHistory();
  items.unshift({
    time: new Date().toISOString(), op, ok: !!ok,
    summary: String(summary || "").slice(0, 300),
    detail: String(detail || "").slice(0, 4000),
  });
  saveHistory(items);
  renderHistory();
}
function renderHistory() {
  const items = loadHistory();
  const badge = $("nav-activity-count");
  badge.hidden = items.length === 0;
  badge.textContent = String(Math.min(items.length, 99));
  const renderInto = (root, limit) => {
    if (!root) return;
    if (items.length === 0) {
      root.innerHTML = "";
      return;
    }
    root.innerHTML = items.slice(0, limit).map((item) => `
      <div class="activity-item">
        <div class="activity-item-head">
          <span class="${item.ok ? "dot-ok" : "dot-bad"}" aria-label="${item.ok ? "succeeded" : "failed"}">${item.ok ? "✓" : "✕"}</span>
          <span class="activity-op">${esc(item.op)}</span>
          <span class="activity-time">${esc(new Date(item.time).toLocaleString())}</span>
          <span>${esc(item.summary)}</span>
        </div>
        ${item.detail ? `<details><summary>Details</summary><pre>${esc(item.detail)}</pre></details>` : ""}
      </div>`).join("");
  };
  renderInto($("activity-list"), 50);
  $("activity-empty").hidden = items.length !== 0;
}

/* ---------------- API ---------------- */
async function apiPost(path, body) {
  let response;
  try {
    response = await fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body || {}),
    });
  } catch {
    const err = new Error("Could not reach the local dashboard server. Is it still running?");
    err.detail = "";
    throw err;
  }
  const payload = await response.json().catch(() => ({}));
  if (!response.ok || payload.ok === false) {
    const err = new Error(payload.error || `Request failed (${response.status}).`);
    err.detail = payload.detail || "";
    err.status = response.status;
    throw err;
  }
  return payload;
}

async function apiGet(path) {
  let response;
  try {
    response = await fetch(path, { headers: { Accept: "application/json" } });
  } catch {
    throw new Error("Could not reach the local dashboard server. Is it still running?");
  }
  const payload = await response.json().catch(() => ({}));
  if (!response.ok || payload.ok === false) {
    throw new Error(payload.error || `Request failed (${response.status}).`);
  }
  return payload;
}

/* Run a long CLI operation as a server job and stream its progress log. */
async function runStreamedRefresh(body, logEl) {
  const start = await apiPost("/api/catalog/refresh", withCatalog({ ...body, stream: true }));
  const jobId = start.job.id;
  let rendered = 0;
  const render = (job) => {
    if (!logEl) return;
    logEl.hidden = false;
    const lines = job.lines || [];
    if (lines.length !== rendered) {
      logEl.textContent = lines.join("\n");
      rendered = lines.length;
      logEl.scrollTop = logEl.scrollHeight;
    }
  };
  render(start.job);
  for (;;) {
    await new Promise((resolve) => setTimeout(resolve, 800));
    const payload = await apiGet(`/api/jobs/${encodeURIComponent(jobId)}`);
    const job = payload.job;
    render(job);
    if (job.status === "done") return job;
    if (job.status === "error") {
      const err = new Error(job.error || "Refresh failed.");
      err.detail = (job.lines || []).join("\n");
      throw err;
    }
  }
}

function catalogPath() {
  return ($("settings-catalog-path").value || "").trim() || null;
}
function withCatalog(body) {
  const path = catalogPath();
  return path ? { ...body, catalog_path: path } : body;
}

/* ---------------- navigation ---------------- */
function navigate(page) {
  if (!PAGE_META[page]) return;
  $$(".page").forEach((el) => el.classList.toggle("is-active", el.dataset.page === page));
  $$(".nav-item").forEach((btn) => {
    const active = btn.dataset.nav === page;
    btn.classList.toggle("is-active", active);
    if (active) btn.setAttribute("aria-current", "page");
    else btn.removeAttribute("aria-current");
  });
  $("page-title").textContent = PAGE_META[page][0];
  $("page-subtitle").textContent = PAGE_META[page][1];
  document.title = `${PAGE_META[page][0]} — Session Migrate Console`;
  window.scrollTo({ top: 0 });
}
$$(".nav-item").forEach((btn) => btn.addEventListener("click", () => {
  navigate(btn.dataset.nav);
  setMobileSidebar(false);
}));
$$("[data-goto]").forEach((el) => el.addEventListener("click", () => navigate(el.dataset.goto)));

/* ---------------- format selects ---------------- */
function populateSelects(formats) {
  formatsCache = formats;
  rebuildVariantIndex();
  for (const [id, cfg] of Object.entries(SELECT_CONFIG)) {
    const select = $(id);
    if (!select) continue;
    const previous = select.value;
    const options = formats.filter((f) => cfg.list === "source" ? f.source : f.target);
    select.innerHTML = "";
    if (cfg.empty !== null) {
      const opt = document.createElement("option");
      opt.value = ""; opt.textContent = cfg.empty;
      select.appendChild(opt);
    }
    for (const fmt of options) {
      const opt = document.createElement("option");
      opt.value = fmt.id;
      opt.textContent = `${fmt.label} (${fmt.id})`;
      select.appendChild(opt);
    }
    const wanted = previous && (options.some((f) => f.id === previous) || cfg.empty !== null)
      ? previous : cfg.value;
    select.value = wanted ?? "";
  }
  // The catalog filter lists the split entries (Antigravity CLI / Desktop),
  // so a query can be scoped to one native store.
  const catalogSelect = $("catalog-format");
  if (catalogSelect) {
    const previous = catalogSelect.value;
    catalogSelect.innerHTML = '<option value="">All formats</option>' +
      sourceChoices().map((v) =>
        `<option value="${esc(v.id)}">${esc(v.label)}` +
        `${v.id !== v.format ? ` (${esc(v.format)})` : ""}</option>`).join("");
    catalogSelect.value = variantById.has(previous) ? previous : "";
  }
  renderQuickChips();
  updateQuickSummary();
  renderFormats($("formats-filter").value || "");
}

/* ---------------- quick transfer (first page) ----------------
   Three steps, nothing else: pick source harness → pick a session from
   its catalog list → pick destination harness → one Transfer button. */
let quickSource = "claude";
let quickTarget = "codex";
let quickSessions = [];
let quickSelectedId = null;

let pickerChoices = { source: [], target: [] };

function renderQuickChips() {
  pickerChoices = { source: sourceChoices(), target: targetChoices() };
  renderPickerOptions("source", quickSource);
  renderPickerOptions("target", quickTarget);
  updatePickerTrigger("source", quickSource);
  updatePickerTrigger("target", quickTarget);
}

function renderPickerOptions(kind, selected) {
  const box = $(`quick-${kind}-options`);
  if (!box) return;
  const needle = ($(`quick-${kind}-search`)?.value || "").trim().toLowerCase();
  const choices = pickerChoices[kind].filter((v) =>
    !needle || v.label.toLowerCase().includes(needle) || v.id.toLowerCase().includes(needle));
  box.innerHTML = choices.length
    ? choices.map((v) => `
      <button type="button" role="option" class="harness-option"
              data-value="${esc(v.id)}" aria-selected="${v.id === selected}">
        <img class="harness-logo" src="${esc(v.logo || "/favicon.svg")}" alt="" width="22" height="22">
        <span>${esc(v.label)}</span>
        <span class="opt-id">${esc(v.id)}</span>
        ${v.id === selected ? '<svg class="icon opt-check" aria-hidden="true"><use href="#i-check"/></svg>' : ""}
      </button>`).join("")
    : '<p class="harness-empty">No harness matches that filter.</p>';
  box.querySelectorAll(".harness-option").forEach((btn) =>
    btn.addEventListener("click", () => {
      if (kind === "source") setQuickSource(btn.dataset.value);
      else setQuickTarget(btn.dataset.value);
      closePicker(kind);
    }));
}

function updatePickerTrigger(kind, id) {
  const value = variant(id);
  const logo = $(`quick-${kind}-logo`);
  const name = $(`quick-${kind}-name`);
  if (logo) {
    logo.src = value.logo || "/favicon.svg";
    logo.alt = "";
  }
  if (name) name.textContent = value.label;
}

function openPicker(kind) {
  closePicker(kind === "source" ? "target" : "source");
  const menu = $(`quick-${kind}-formats`);
  const trigger = $(`quick-${kind}-trigger`);
  if (!menu || !trigger) return;
  menu.hidden = false;
  trigger.setAttribute("aria-expanded", "true");
  const search = $(`quick-${kind}-search`);
  if (search) {
    search.value = "";
    renderPickerOptions(kind, kind === "source" ? quickSource : quickTarget);
    search.focus();
  }
}

function closePicker(kind) {
  const menu = $(`quick-${kind}-formats`);
  const trigger = $(`quick-${kind}-trigger`);
  if (menu) menu.hidden = true;
  if (trigger) trigger.setAttribute("aria-expanded", "false");
}

function wirePicker(kind) {
  $(`quick-${kind}-trigger`)?.addEventListener("click", () => {
    const menu = $(`quick-${kind}-formats`);
    if (menu && menu.hidden) openPicker(kind);
    else closePicker(kind);
  });
  $(`quick-${kind}-search`)?.addEventListener("input", () =>
    renderPickerOptions(kind, kind === "source" ? quickSource : quickTarget));
  $(`quick-${kind}-formats`)?.addEventListener("keydown", (event) => {
    if (event.key === "Escape") { closePicker(kind); $(`quick-${kind}-trigger`).focus(); }
  });
}
wirePicker("source");
wirePicker("target");
document.addEventListener("click", (event) => {
  for (const kind of ["source", "target"]) {
    const picker = $(`quick-${kind}-picker`);
    if (picker && !picker.contains(event.target)) closePicker(kind);
  }
});

function setQuickSource(id) {
  if (!id) return;
  if (id !== quickSource) {
    quickSource = id;
    quickSelectedId = null;
    loadQuickSessions();
  }
  renderQuickChips();
  updateQuickSummary();
}

function setQuickTarget(id) {
  if (!id) return;
  quickTarget = id;
  renderQuickChips();
  updateQuickSummary();
}

function selectedQuickSession() {
  return quickSessions.find((e) => e.catalog_id === quickSelectedId) || null;
}

function setQuickButton(label, disabled) {
  const btn = $("btn-quick-transfer");
  if (!btn) return;
  btn.disabled = disabled;
  btn.innerHTML = `<svg class="icon" aria-hidden="true"><use href="#i-send"/></svg>${esc(label)}`;
}

function updateQuickSummary() {
  const summary = $("quick-summary");
  if (!summary) return;
  const entry = selectedQuickSession();
  if (!entry) {
    setQuickButton("Select a session first", true);
    summary.textContent = quickSessions.length
      ? "Choose a session above, then pick a destination."
      : "Choose your harness and refresh the session list.";
    return;
  }
  setQuickButton(`Transfer to ${variant(quickTarget).label}`, false);
  const title = entry.title || entry.session_id || entry.filename_session_id || "session";
  summary.textContent =
    `${variant(quickSource).label} → ${variant(quickTarget).label} · ${title}`;
}

function renderQuickSessions() {
  const list = $("quick-sessions-list");
  if (!list) return;
  const filter = ($("quick-sessions-filter")?.value || "").trim().toLowerCase();
  const filtered = filter
    ? quickSessions.filter((e) => [e.title, e.session_id, e.filename_session_id, e.catalog_id]
        .some((v) => String(v || "").toLowerCase().includes(filter)))
    : quickSessions;
  const count = $("quick-sessions-count");
  if (count) count.textContent = String(filtered.length);
  list.innerHTML = filtered.map((entry) => {
    const title = entry.title || entry.session_id || entry.filename_session_id || "Untitled session";
    const meta = [
      entry.session_id || entry.filename_session_id,
      entry.started_at ? new Date(entry.started_at).toLocaleString() : null,
      entry.kind,
      entry.status,
    ].filter(Boolean);
    const checked = entry.catalog_id === quickSelectedId ? " checked" : "";
    const inputId = `quick-session-${entry.catalog_id}`;
    return `<div class="quick-session" data-catalog-id="${esc(entry.catalog_id)}">
      <input class="session-radio" type="radio" id="${esc(inputId)}"
             name="quick-session" value="${esc(entry.catalog_id)}"${checked}>
      <label class="session-body" for="${esc(inputId)}">
        <span class="session-title">${esc(title)}</span>
        <span class="session-meta">${meta.map((part) =>
          `<span>${esc(part)}</span>`).join('<span class="sep">·</span>')}</span>
        <span class="session-preview is-loading" data-preview="${esc(entry.catalog_id)}">
          Loading preview…</span>
      </label>
      <button type="button" class="icon-btn session-more" data-conversation="${esc(entry.catalog_id)}"
              title="Show conversation" aria-label="Show conversation">
        <svg class="icon" aria-hidden="true"><use href="#i-chat"/></svg>
      </button>
    </div>`;
  }).join("");
  list.querySelectorAll(".session-radio").forEach((input) =>
    input.addEventListener("change", () => {
      quickSelectedId = input.value;
      updateQuickSummary();
    }));
  list.querySelectorAll("[data-conversation]").forEach((btn) =>
    btn.addEventListener("click", () => openConversation(btn.dataset.conversation, false)));
  loadSessionPreviews(filtered.slice(0, 8).map((entry) => entry.catalog_id));
  const empty = $("quick-sessions-empty");
  if (quickSessions.length === 0) {
    empty.hidden = false;
    empty.textContent = `No ${variant(quickSource).label} sessions found yet. ` +
      "Click “Refresh” to scan your agent homes.";
  } else if (filtered.length === 0) {
    empty.hidden = false;
    empty.textContent = "No sessions match your filter.";
  } else {
    empty.hidden = true;
  }
}

/* ---------------- conversation previews ---------------- */
const previewCache = new Map();
let previewQueue = Promise.resolve();

function loadSessionPreviews(ids) {
  for (const id of ids) {
    if (previewCache.has(id)) {
      paintPreview(id);
      continue;
    }
    previewQueue = previewQueue.then(async () => {
      try {
        const payload = await apiPost("/api/preview", withCatalog({ catalog_id: id }));
        previewCache.set(id, payload);
      } catch (err) {
        previewCache.set(id, { error: err.message });
      }
      paintPreview(id);
    });
  }
}

function paintPreview(id) {
  const data = previewCache.get(id);
  const el = document.querySelector(`[data-preview="${CSS.escape(id)}"]`);
  if (!el || !data) return;
  el.classList.remove("is-loading");
  if (data.error) {
    el.textContent = "Preview unavailable.";
    return;
  }
  if (!data.supported) {
    el.textContent = data.reason || "Preview is not supported for this harness.";
    return;
  }
  const first = (data.messages || [])[0];
  if (!first) {
    el.textContent = "No readable messages in this session.";
    return;
  }
  const oneLine = first.text.replace(/\s+/g, " ");
  el.textContent = `${first.role === "assistant" ? "Agent: " : ""}${oneLine.slice(0, 160)}`;
  el.title = oneLine;
}

let conversationCatalogId = null;
async function openConversation(catalogId, full) {
  conversationCatalogId = catalogId;
  $("conversation-modal").hidden = false;
  $("btn-conversation-close").focus();
  const body = $("conversation-body");
  const meta = $("conversation-meta");
  const more = $("btn-conversation-more");
  body.innerHTML = '<p class="quick-status"><span class="spinner" aria-hidden="true"></span>' +
    "Loading conversation…</p>";
  meta.textContent = "";
  $("conversation-title").textContent = "Conversation";
  more.hidden = true;
  try {
    const data = await apiPost("/api/preview", withCatalog({ catalog_id: catalogId, full }));
    if (!data.supported) {
      body.innerHTML = `<p class="hint">${esc(data.reason || "Preview is not supported.")}</p>`;
      return;
    }
    $("conversation-title").textContent = data.title || "Conversation";
    const parts = [data.session_id, data.started_at, data.cwd].filter(Boolean);
    if (data.total_messages) {
      parts.push(`${(data.messages || []).length} of ${data.total_messages} messages`);
    }
    meta.textContent = parts.join(" · ");
    body.innerHTML = (data.messages || []).map((message) => `
      <div class="conversation-message is-${esc(message.role)}">
        <span class="role">
          <svg class="icon" aria-hidden="true"><use href="#${message.role === "user" ? "i-upload" : "i-chat"}"/></svg>
          ${esc(message.role)}</span>
        <div class="text">${esc(message.text)}</div>
        ${message.truncated ? '<div class="more-note">Message truncated.</div>' : ""}
      </div>`).join("") || '<p class="hint">No readable messages.</p>';
    more.hidden = full || !data.truncated;
  } catch (err) {
    body.innerHTML = `<div class="error-box"><strong>Could not load the conversation</strong>` +
      `<span>${esc(err.message)}</span></div>`;
  }
}

function closeConversation() {
  $("conversation-modal").hidden = true;
  conversationCatalogId = null;
}
$("btn-conversation-close").addEventListener("click", closeConversation);
$("conversation-modal").addEventListener("click", (event) => {
  if (event.target === event.currentTarget) closeConversation();
});
$("btn-conversation-more").addEventListener("click", () => {
  if (conversationCatalogId) openConversation(conversationCatalogId, true);
});

function showQuickSessionsError(err) {
  const box = $("quick-sessions-error");
  if (!box) return;
  box.hidden = false;
  box.innerHTML = `<strong>Could not load sessions</strong><span>${esc(err.message)}</span>` +
    (err.detail
      ? `<details><summary>Engine output</summary><pre>${esc(err.detail)}</pre></details>`
      : "");
}

async function loadQuickSessions() {
  const loading = $("quick-sessions-loading");
  const error = $("quick-sessions-error");
  if (loading) loading.hidden = false;
  if (error) { error.hidden = true; error.innerHTML = ""; }
  try {
    const source = variant(quickSource);
    const payload = await apiPost("/api/catalog/list", withCatalog({
      format: source.format,
      roots: source.root ? [source.root] : [],
      limit: 200,
    }));
    quickSessions = Array.isArray(payload.data) ? payload.data : [];
    if (quickSelectedId &&
        !quickSessions.some((e) => e.catalog_id === quickSelectedId)) {
      quickSelectedId = null;
    }
    renderQuickSessions();
  } catch (err) {
    quickSessions = [];
    renderQuickSessions();
    showQuickSessionsError(err);
  } finally {
    if (loading) loading.hidden = true;
    updateQuickSummary();
  }
}

$("quick-sessions-list")?.addEventListener("change", (event) => {
  if (event.target.name === "quick-session") {
    quickSelectedId = event.target.value;
    updateQuickSummary();
  }
});
$("quick-sessions-filter")?.addEventListener("input", renderQuickSessions);
$("btn-quick-refresh")?.addEventListener("click", async () => {
  setBusy($("btn-quick-refresh"), true, "Refreshing…");
  try {
    await runStreamedRefresh({ validate: false }, $("quick-refresh-log"));
    toast("Session list refreshed.");
    await loadQuickSessions();
  } catch (err) {
    showQuickSessionsError(err);
    toast(`Refresh failed: ${err.message}`, "error");
  } finally {
    setBusy($("btn-quick-refresh"), false);
  }
});
$("btn-quick-transfer")?.addEventListener("click", async () => {
  const entry = selectedQuickSession();
  if (!entry) return;
  await runOperation({
    button: $("btn-quick-transfer"), prefix: "quick", op: "Transfer",
    fn: () => apiPost("/api/transfer", withCatalog({
      mode: "catalog_id", catalog_id: entry.catalog_id,
      to: variant(quickTarget).format, dry_run: false,
    })),
  });
});

/* ---------------- busy + result rendering ---------------- */
function setBusy(button, busy, busyText = "Working…") {
  if (!button) return;
  if (busy) {
    button.dataset.label = button.innerHTML;
    button.disabled = true;
    button.innerHTML = `<span class="spinner" aria-hidden="true"></span>${esc(busyText)}`;
  } else {
    button.disabled = false;
    if (button.dataset.label) button.innerHTML = button.dataset.label;
  }
}

function hideResult(prefix) {
  const empty = $(`${prefix}-empty`); if (empty) empty.hidden = false;
  const result = $(`${prefix}-result`); if (result) result.hidden = true;
  const error = $(`${prefix}-error`); if (error) { error.hidden = true; error.innerHTML = ""; }
}

function showError(prefix, err) {
  const empty = $(`${prefix}-empty`); if (empty) empty.hidden = true;
  const result = $(`${prefix}-result`); if (result) result.hidden = true;
  const box = $(`${prefix}-error`);
  if (!box) return;
  box.hidden = false;
  box.innerHTML = `<strong>Something went wrong</strong><span>${esc(err.message)}</span>` +
    (err.detail ? `<details><summary>Engine output</summary><pre>${esc(err.detail)}</pre></details>` : "");
}

function warningText(w) {
  if (typeof w === "string") return w;
  if (w && typeof w === "object") return w.message || w.code || JSON.stringify(w);
  return String(w ?? "");
}

function showResult(prefix, data, opLabel) {
  const empty = $(`${prefix}-empty`); if (empty) empty.hidden = true;
  const error = $(`${prefix}-error`); if (error) { error.hidden = true; error.innerHTML = ""; }
  const box = $(`${prefix}-result`);
  if (!box) return;
  box.hidden = false;
  if (data === null || data === undefined) {
    box.innerHTML = `<p class="empty-title">Done</p><p>The engine finished without structured output.</p>`;
    return;
  }
  const warnings = Array.isArray(data.warnings) ? data.warnings : [];
  const isMigration = "session_id" in data && "target_format" in data;
  const badge = warnings.length
    ? `<span class="result-badge warn">${esc(opLabel)} complete with ${warnings.length} warning${warnings.length === 1 ? "" : "s"}</span>`
    : `<span class="result-badge ok">${esc(opLabel)} complete</span>`;

  let kv = "";
  const rows = [];
  const push = (label, value) => {
    if (value !== undefined && value !== null && value !== "") rows.push([label, String(value)]);
  };
  if (isMigration) {
    push("Route", `${data.source_format || "?"} → ${data.target_format || "?"}`);
    push("New session ID", data.session_id);
    push("Records", data.records !== undefined ? numberFmt(data.records) : null);
    push("Dry run", data.dry_run ? "yes — nothing installed" : "no");
    push("Output", data.output);
    push("Manifest", data.manifest);
    push("Working directory", data.cwd);
    push("SHA-256", data.sha256);
  } else {
    push("Detected format", data.format ? fmtLabel(data.format) : null);
    push("Records", data.records !== undefined ? numberFmt(data.records) : null);
    push("Size", data.bytes !== undefined ? `${numberFmt(data.bytes)} bytes` : null);
    push("Session ID", data.session_id);
    push("Working directory", data.cwd);
    push("CLI version", data.cli_version);
    push("Started", data.started_at);
    push("Tool calls / results", (data.tool_calls !== undefined)
      ? `${data.tool_calls} / ${data.tool_results ?? 0}` : null);
    push("SHA-256", data.sha256);
    push("Path", data.path);
  }
  if (rows.length) {
    kv = `<dl class="kv">${rows.map(([k, v]) =>
      `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join("")}</dl>`;
  }

  const countChips = (title, obj) => {
    if (!obj || typeof obj !== "object" || Array.isArray(obj)) return "";
    const entries = Object.entries(obj);
    if (!entries.length) return "";
    return `<p class="drop-title">${esc(title)}</p><div class="count-grid">${entries.map(
      ([k, v]) => `<span class="count-chip">${esc(k)} · <b>${esc(numberFmt(v))}</b></span>`).join("")}</div>`;
  };

  const dropped = countChips("Dropped or transformed events", data.dropped_events);
  const counts =
    countChips("Record types", data.record_types) +
    countChips("Roles", data.roles) +
    countChips("Content blocks", data.content_blocks) +
    countChips("Event types", data.event_types);

  const warnHtml = warnings.length
    ? `<div class="warn-list"><h3>Review before you resume</h3><ul>${warnings.map(
        (w) => `<li>${esc(warningText(w))}</li>`).join("")}</ul></div>`
    : "";

  const copyButtons = [];
  if (data.session_id) copyButtons.push(`<button type="button" class="btn btn-secondary btn-small" data-copy="${esc(data.session_id)}">${isMigration ? "Copy new session ID" : "Copy session ID"}</button>`);
  if (data.output) copyButtons.push(`<button type="button" class="btn btn-secondary btn-small" data-copy="${esc(data.output)}">Copy output path</button>`);
  if (data.manifest) copyButtons.push(`<button type="button" class="btn btn-secondary btn-small" data-copy="${esc(data.manifest)}">Copy manifest path</button>`);
  if (data.path) copyButtons.push(`<button type="button" class="btn btn-secondary btn-small" data-copy="${esc(data.path)}">Copy source path</button>`);

  box.innerHTML = `
    <div class="result-head">${badge}</div>
    ${kv}${warnHtml}${dropped}${counts}
    ${copyButtons.length ? `<div class="result-actions">${copyButtons.join("")}</div>` : ""}
    <details class="raw-json"><summary>Raw JSON</summary><pre>${esc(JSON.stringify(data, null, 2))}</pre></details>`;
  box.querySelectorAll("[data-copy]").forEach((btn) =>
    btn.addEventListener("click", () => copyText(btn.dataset.copy)));
}

/* Central runner: busy state, errors, history, result panel. */
async function runOperation({ button, prefix, op, fn, onData }) {
  setBusy(button, true);
  try {
    const payload = await fn();
    if (onData) onData(payload);
    else showResult(prefix, payload.data, op);
    const summary = payload.data?.session_id || payload.data?.output ||
      payload.data?.format || op;
    addHistory(op, true, summary, JSON.stringify(payload.data ?? {}, null, 2));
    toast(`${op} complete.`);
    return payload;
  } catch (err) {
    showError(prefix, err);
    addHistory(op, false, err.message, err.detail || "");
    toast(`${op} failed: ${err.message}`, "error");
    return null;
  } finally {
    setBusy(button, false);
  }
}

/* ---------------- confirm modal ---------------- */
let confirmResolver = null;
function openConfirm(title, bodyText, okText = "Continue") {
  lastFocus = document.activeElement;
  $("confirm-title").textContent = title;
  $("confirm-body").textContent = bodyText;
  $("confirm-ok").textContent = okText;
  $("confirm-modal").hidden = false;
  $("confirm-cancel").focus();
  return new Promise((resolve) => { confirmResolver = resolve; });
}
function closeConfirm(value) {
  $("confirm-modal").hidden = true;
  if (confirmResolver) confirmResolver(value);
  confirmResolver = null;
  if (lastFocus) lastFocus.focus();
}
$("confirm-ok").addEventListener("click", () => closeConfirm(true));
$("confirm-cancel").addEventListener("click", () => closeConfirm(false));
$("confirm-modal").addEventListener("click", (e) => { if (e.target === e.currentTarget) closeConfirm(false); });
document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape") return;
  if (!$("confirm-modal").hidden) closeConfirm(false);
  if (!$("details-modal").hidden) closeDetails();
});

/* ---------------- native picker ---------------- */
async function pickInto(inputId, kind, title) {
  try {
    const payload = await apiPost("/api/pick", { kind, title });
    if (payload.path) {
      $(inputId).value = payload.path;
      clearFieldError(inputId);
      toast("Path selected.");
    } else {
      toast("No file selected.", "warn");
    }
  } catch (err) {
    toast(`${err.message} Paste or type the path instead.`, "warn");
  }
}
function wirePick(buttonId, inputId, kind, title) {
  $(buttonId)?.addEventListener("click", () => pickInto(inputId, kind, title));
}
wirePick("btn-inspect-pick", "inspect-path", "file", "Select a session transcript");
wirePick("btn-convert-pick-source", "convert-path", "file", "Select a session transcript");
wirePick("btn-convert-pick-output", "convert-output", "save-file", "Save converted session as");
wirePick("btn-import-pick-source", "import-path", "file", "Select a session transcript");
wirePick("btn-catalog-pick-discover", "catalog-discover-under", "directory", "Discover agent homes under");
wirePick("btn-root-pick", "root-path", "directory", "Select an agent home root");

/* ---------------- field validation helpers ---------------- */
function fieldError(inputId, errorId, message) {
  const input = $(inputId); const box = $(errorId);
  if (input) input.setAttribute("aria-invalid", "true");
  if (box) { box.textContent = message; box.hidden = false; }
  return false;
}
function clearFieldError(inputId) {
  const input = $(inputId);
  if (input) input.removeAttribute("aria-invalid");
  const map = {
    "inspect-path": "inspect-path-error", "convert-path": "convert-path-error",
    "convert-output": "convert-output-error", "import-path": "import-path-error",
    "transfer-catalog-id": "transfer-select-error", "transfer-title": "transfer-select-error",
    "transfer-source-id": "transfer-select-error",
  };
  const box = map[inputId] ? $(map[inputId]) : null;
  if (box) box.hidden = true;
}
function requireValue(inputId, errorId, message) {
  clearFieldError(inputId);
  if (!($(inputId).value || "").trim()) return fieldError(inputId, errorId, message);
  return true;
}
function advancedValues(prefix) {
  const val = (id) => ($(id)?.value || "").trim();
  const body = {};
  const sessionId = val(`${prefix}-session-id`); if (sessionId) body.session_id = sessionId;
  const cwd = val(`${prefix}-cwd`); if (cwd) body.cwd = cwd;
  const model = val(`${prefix}-model`); if (model) body.model = model;
  const provider = val(`${prefix}-model-provider`); if (provider) body.model_provider = provider;
  const versionEl = $(`${prefix}-target-cli-version`);
  if (versionEl && versionEl.value.trim()) body.target_cli_version = versionEl.value.trim();
  const cliEl = $(`${prefix}-target-cli`);
  if (cliEl && cliEl.value.trim()) body.target_cli = cliEl.value.trim();
  return body;
}

/* ---------------- inspect ---------------- */
$("form-inspect").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!requireValue("inspect-path", "inspect-path-error", "Enter the path of a session transcript.")) return;
  await runOperation({
    button: $("btn-inspect"), prefix: "inspect", op: "Inspect",
    fn: () => apiPost("/api/inspect", {
      path: $("inspect-path").value.trim(),
      format: $("inspect-format").value || null,
    }),
  });
});

/* ---------------- convert ---------------- */
$("form-convert").addEventListener("submit", async (event) => {
  event.preventDefault();
  let valid = requireValue("convert-path", "convert-path-error", "Enter the source session path.");
  valid = requireValue("convert-output", "convert-output-error", "Enter where the converted file should be written.") && valid;
  if (!valid) return;
  const confirmed = await openConfirm(
    "Write converted file?",
    `Convert ${$("convert-path").value.trim()} to ${fmtLabel($("convert-to").value)} ` +
    `and write ${$("convert-output").value.trim()} (plus its manifest). ` +
    "The engine refuses to overwrite existing files; the source is never modified.",
    "Write file",
  );
  if (!confirmed) return;
  await runOperation({
    button: $("btn-convert"), prefix: "convert", op: "Convert",
    fn: () => apiPost("/api/convert", {
      path: $("convert-path").value.trim(),
      format: $("convert-format").value || null,
      to: $("convert-to").value,
      output: $("convert-output").value.trim(),
      ...advancedValues("convert"),
    }),
  });
});

/* ---------------- import ---------------- */
$("import-to").addEventListener("change", () => {
  const unsupported = ["opencode", "kilo"].includes($("import-to").value);
  $("import-home-hint").textContent = unsupported
    ? "OpenCode / Kilo import uses the official CLI — the home field will be rejected. Leave it empty."
    : "OpenCode and Kilo always use their official CLI and ignore a home path.";
});
$("form-import").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!requireValue("import-path", "import-path-error", "Enter the source session path.")) return;
  const dryRun = $("import-dry-run").checked;
  if (!dryRun) {
    const confirmed = await openConfirm(
      "Install into the target tool?",
      `Import into ${fmtLabel($("import-to").value)}` +
      ($("import-home").value.trim() ? ` under ${$("import-home").value.trim()}` : " (default home)") +
      ". This writes a new native session; existing sessions are never overwritten and the source file is untouched.",
      "Install session",
    );
    if (!confirmed) return;
  }
  await runOperation({
    button: $("btn-import"), prefix: "import", op: dryRun ? "Import (dry run)" : "Import",
    fn: () => apiPost("/api/import", {
      path: $("import-path").value.trim(),
      format: $("import-format").value || null,
      to: $("import-to").value,
      home: $("import-home").value.trim() || null,
      dry_run: dryRun,
      ...advancedValues("import"),
    }),
  });
});

/* ---------------- transfer ---------------- */
function setTransferMode(mode) {
  transferMode = mode;
  $$("[data-transfer-mode]").forEach((btn) => {
    const active = btn.dataset.transferMode === mode;
    btn.classList.toggle("is-active", active);
    btn.setAttribute("aria-selected", String(active));
  });
  $$("[data-mode-panel]").forEach((panel) => {
    panel.hidden = panel.dataset.modePanel !== mode;
  });
  clearFieldError("transfer-catalog-id");
}
$$("[data-transfer-mode]").forEach((btn) =>
  btn.addEventListener("click", () => setTransferMode(btn.dataset.transferMode)));

$("form-transfer").addEventListener("submit", async (event) => {
  event.preventDefault();
  const body = { mode: transferMode, to: $("transfer-to").value || null, dry_run: $("transfer-dry-run").checked };
  if (transferMode === "catalog_id") {
    if (!requireValue("transfer-catalog-id", "transfer-select-error", "Paste a catalog ID (Catalog → Details).")) return;
    body.catalog_id = $("transfer-catalog-id").value.trim();
  } else if (transferMode === "title") {
    if (!requireValue("transfer-title", "transfer-select-error", "Enter a session title from the catalog.")) return;
    body.title = $("transfer-title").value.trim();
    body.from = $("transfer-from").value || null;
  } else {
    if (!requireValue("transfer-source-id", "transfer-select-error", "Enter the native source session ID.")) return;
    body.source_id = $("transfer-source-id").value.trim();
    body.from = $("transfer-from").value;
  }
  const extra = [
    ["transfer-source-home", "source_home"], ["transfer-source-cwd", "source_cwd"],
    ["transfer-source-cli", "source_cli"], ["transfer-home", "home"],
    ["transfer-cwd", "cwd"], ["transfer-session-id", "session_id"],
  ];
  for (const [id, key] of extra) {
    const value = ($(id)?.value || "").trim();
    if (value) body[key] = value;
  }
  if (!body.dry_run) {
    const confirmed = await openConfirm(
      "Install the transferred session?",
      `Transfer into ${fmtLabel(body.to || "the default target")}. ` +
      "A new native session will be installed; the source is never modified.",
      "Install session",
    );
    if (!confirmed) return;
  }
  await runOperation({
    button: $("btn-transfer"), prefix: "transfer",
    op: body.dry_run ? "Transfer (dry run)" : "Transfer",
    fn: () => apiPost("/api/transfer", withCatalog(body)),
  });
});

/* ---------------- catalog ---------------- */
function catalogQueryBody() {
  const selected = $("catalog-format").value || null;
  const scope = selected ? variant(selected) : null;
  return withCatalog({
    format: scope ? scope.format : null,
    roots: scope && scope.root ? [scope.root] : [],
    limit: Number($("catalog-limit").value || 50),
    include_paths: $("catalog-include-paths").checked,
    query: $("catalog-query").value.trim(),
  });
}

function renderCatalogRows(entries) {
  catalogEntries = entries;
  const body = $("catalog-table-body");
  $("catalog-empty").hidden = entries.length !== 0;
  body.innerHTML = entries.map((entry, index) => {
    const title = entry.title || entry.session_id || entry.filename_session_id || "—";
    return `<tr>
      <td><span class="fmt-chip"><img src="${esc(logoFor(entry.format))}" alt="">${esc(entry.format || "—")}</span></td>
      <td class="title-cell" title="${esc(title)}">${esc(title)}</td>
      <td>${esc(entry.kind || "—")}</td>
      <td>${esc(entry.status || "—")}</td>
      <td class="id-cell" title="${esc(entry.session_id || "")}">${esc(shortId(entry.session_id || entry.filename_session_id || "—"))}</td>
      <td class="id-cell" title="${esc(entry.catalog_id || "")}">${esc(shortId(entry.catalog_id || "—"))}</td>
      <td><span class="row-actions">
        <button type="button" class="btn btn-secondary btn-small" data-catalog-details="${index}">Details</button>
        <button type="button" class="btn btn-primary btn-small" data-catalog-transfer="${index}">Transfer</button>
      </span></td>
    </tr>`;
  }).join("");
  body.querySelectorAll("[data-catalog-details]").forEach((btn) =>
    btn.addEventListener("click", () => openDetails(catalogEntries[Number(btn.dataset.catalogDetails)])));
  body.querySelectorAll("[data-catalog-transfer]").forEach((btn) =>
    btn.addEventListener("click", () => transferFromEntry(catalogEntries[Number(btn.dataset.catalogTransfer)])));
}

function setCatalogStatus(text) { $("catalog-status").textContent = text; }
function showCatalogError(err) {
  const box = $("catalog-error");
  box.hidden = false;
  box.innerHTML = `<strong>Catalog error</strong><span>${esc(err.message)}</span>` +
    (err.detail ? `<details><summary>Engine output</summary><pre>${esc(err.detail)}</pre></details>` : "");
}
function clearCatalogError() { $("catalog-error").hidden = true; $("catalog-error").innerHTML = ""; }

async function loadCatalog({ search }) {
  clearCatalogError();
  const body = catalogQueryBody();
  if (search && !body.query) {
    toast("Type a search query first — or use List all.", "warn");
    $("catalog-query").focus();
    return null;
  }
  const op = search ? "Catalog search" : "Catalog list";
  const button = search ? $("btn-catalog-search") : $("btn-catalog-list");
  setBusy(button, true);
  try {
    const payload = await apiPost(search ? "/api/catalog/search" : "/api/catalog/list", body);
    const entries = Array.isArray(payload.data) ? payload.data : [];
    renderCatalogRows(entries);
    setCatalogStatus(`${entries.length} session${entries.length === 1 ? "" : "s"} shown` +
      (entries.length >= body.limit ? ` (limit ${body.limit} — raise Rows to see more)` : ""));
    addHistory(op, true, `${entries.length} results`);
    return payload;
  } catch (err) {
    showCatalogError(err);
    addHistory(op, false, err.message, err.detail || "");
    toast(`${op} failed: ${err.message}`, "error");
    return null;
  } finally {
    setBusy(button, false);
  }
}
$("form-catalog-search").addEventListener("submit", (event) => {
  event.preventDefault();
  loadCatalog({ search: true });
});
$("btn-catalog-list").addEventListener("click", () => loadCatalog({ search: false }));

$("btn-catalog-refresh").addEventListener("click", async () => {
  clearCatalogError();
  setBusy($("btn-catalog-refresh"), true, "Refreshing…");
  setCatalogStatus("Scanning configured agent homes…");
  try {
    const job = await runStreamedRefresh({
      validate: $("catalog-validate").checked,
      discover_under: $("catalog-discover-under").value.trim() || null,
    }, $("catalog-refresh-log"));
    const data = job.data || {};
    const errors = Number(data.root_errors || 0);
    setCatalogStatus(
      `Refresh complete: ${numberFmt(data.files_seen)} files seen, ` +
      `${numberFmt(data.scanned)} scanned, ${numberFmt(data.unchanged)} unchanged` +
      (errors ? `, ${errors} root error${errors === 1 ? "" : "s"} (see Activity)` : "") + ".");
    addHistory("Catalog refresh", errors === 0,
      `${data.files_seen ?? "?"} files seen`, JSON.stringify(data, null, 2));
    toast(errors ? "Catalog refreshed with root errors — see status line." : "Catalog refreshed.", errors ? "warn" : "ok");
    await loadCatalogRoots();
  } catch (err) {
    showCatalogError(err);
    addHistory("Catalog refresh", false, err.message, err.detail || "");
    toast(`Catalog refresh failed: ${err.message}`, "error");
  } finally {
    setBusy($("btn-catalog-refresh"), false);
  }
});

/* catalog details modal */
function closeDetails() {
  $("details-modal").hidden = true;
  if (lastFocus) lastFocus.focus();
}
function kvHtml(obj, keys) {
  const rows = keys.map((key) => [key, obj?.[key]]).filter(([, v]) => v !== undefined && v !== null && v !== "");
  return rows.length
    ? `<dl class="kv">${rows.map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join("")}</dl>`
    : `<p>No details available.</p>`;
}
async function openDetails(entry) {
  if (!entry) return;
  currentEntry = entry;
  lastFocus = document.activeElement;
  $("details-title").textContent = entry.title || "Catalog entry";
  $("details-body").innerHTML = kvHtml(entry, [
    "format", "kind", "status", "lifecycle", "title", "session_id", "catalog_id", "started_at", "cli_version", "records",
  ]) + `<p class="hint">Loading full details…</p>`;
  $("details-modal").hidden = false;
  $("btn-details-close").focus();
  try {
    const payload = await apiPost("/api/catalog/show", withCatalog({
      catalog_id: entry.catalog_id,
      include_paths: $("catalog-include-paths").checked,
    }));
    currentEntry = payload.data || entry;
    $("details-body").innerHTML = kvHtml(currentEntry, [
      "format", "kind", "status", "lifecycle", "reason", "title", "title_kind", "session_id",
      "filename_session_id", "catalog_id", "started_at", "cli_version", "records", "bytes",
      "history_mode", "path", "cwd", "root",
    ]);
  } catch (err) {
    $("details-body").innerHTML = kvHtml(entry, [
      "format", "kind", "status", "title", "session_id", "catalog_id",
    ]) + `<div class="error-box"><strong>Could not load full entry</strong><span>${esc(err.message)}</span></div>`;
  }
}
function transferFromEntry(entry) {
  if (!entry?.catalog_id) { toast("This entry has no catalog ID.", "error"); return; }
  closeDetails();
  setTransferMode("catalog_id");
  $("transfer-catalog-id").value = entry.catalog_id;
  navigate("transfer");
  toast("Catalog ID filled — choose a target and run the transfer.");
}
$("btn-details-close").addEventListener("click", closeDetails);
$("details-modal").addEventListener("click", (e) => { if (e.target === e.currentTarget) closeDetails(); });
$("btn-details-copy").addEventListener("click", () => copyText(currentEntry?.catalog_id || "", "Catalog ID copied"));
$("btn-details-transfer").addEventListener("click", () => transferFromEntry(currentEntry));

/* ---------------- roots ---------------- */
async function loadCatalogRoots() {
  const box = $("roots-list");
  try {
    const payload = await apiPost("/api/catalog/roots", withCatalog({ action: "list" }));
    const roots = Array.isArray(payload.data) ? payload.data : [];
    if (!roots.length) {
      box.innerHTML = `<p class="hint">No registered roots yet. Refreshing the catalog auto-registers the default homes.</p>`;
      return;
    }
    box.innerHTML = roots.map((root) => `
      <div class="root-row">
        <span class="fmt-chip"><img src="${esc(logoFor(root.format))}" alt="">${esc(root.format || "—")}</span>
        <span class="mono">${esc(root.path || "—")}</span>
        <span class="hint">#${esc(root.id)} · ${esc(root.source || "")} · ${esc(root.last_scan_status || "not scanned")}</span>
        <button type="button" class="btn btn-danger-ghost btn-small" data-root-remove="${esc(root.id)}">Remove</button>
      </div>`).join("");
    box.querySelectorAll("[data-root-remove]").forEach((btn) =>
      btn.addEventListener("click", async () => {
        const confirmed = await openConfirm(
          "Remove this root?",
          "Only its catalog rows are removed. Native session files are not changed.",
          "Remove root",
        );
        if (!confirmed) return;
        try {
          await apiPost("/api/catalog/roots", withCatalog({ action: "remove", root_id: Number(btn.dataset.rootRemove) }));
          addHistory("Remove root", true, `#${btn.dataset.rootRemove}`);
          toast("Root removed (catalog rows only).");
          await loadCatalogRoots();
        } catch (err) {
          $("root-error").textContent = err.message;
          $("root-error").hidden = false;
        }
      }));
  } catch (err) {
    box.innerHTML = `<p class="hint">Could not load roots: ${esc(err.message)}</p>`;
  }
}
$("btn-root-list").addEventListener("click", loadCatalogRoots);
$("form-root-add").addEventListener("submit", async (event) => {
  event.preventDefault();
  $("root-error").hidden = true;
  const path = $("root-path").value.trim();
  if (!path) {
    $("root-error").textContent = "Enter the agent home path to register.";
    $("root-error").hidden = false;
    $("root-path").focus();
    return;
  }
  setBusy($("btn-root-add"), true);
  try {
    await apiPost("/api/catalog/roots", withCatalog({
      action: "add", path, format: $("root-format").value,
    }));
    addHistory("Add root", true, path);
    toast("Root registered. Refresh the catalog to scan it.");
    $("root-path").value = "";
    await loadCatalogRoots();
  } catch (err) {
    $("root-error").textContent = err.message;
    $("root-error").hidden = false;
    addHistory("Add root", false, err.message, err.detail || "");
  } finally {
    setBusy($("btn-root-add"), false);
  }
});

/* ---------------- formats page ---------------- */
function formatTiles() {
  const tiles = [];
  for (const f of formatsCache) {
    const variants = Array.isArray(f.variants) && f.variants.length > 1 ? f.variants : null;
    if (!variants) {
      tiles.push({
        key: f.id, label: f.label, formatId: f.id, logo: f.logo,
        source: f.source, target: f.target, note: f.note || "",
      });
      continue;
    }
    for (const v of variants) {
      tiles.push({
        key: v.id, label: v.label, formatId: v.format, logo: v.logo || f.logo,
        source: v.source, target: v.target, note: f.note || "",
      });
    }
  }
  return tiles;
}

function renderFormats(filterText = "") {
  const grid = $("formats-grid");
  const needle = filterText.trim().toLowerCase();
  const list = formatTiles().filter((t) =>
    !needle || t.key.toLowerCase().includes(needle) || t.label.toLowerCase().includes(needle));
  $("formats-empty").hidden = list.length !== 0;
  grid.innerHTML = list.map((t) => `
    <article class="format-tile">
      <div class="format-tile-head">
        <img class="harness-logo" src="${esc(t.logo || "/favicon.svg")}" alt="" width="26" height="26">
        <div>
          <h3>${esc(t.label)}</h3>
          <span class="fid">${esc(t.key)}</span>
        </div>
      </div>
      ${t.note ? `<p>${esc(t.note)}</p>` : ""}
      <div class="route-tags">
        ${t.source ? `<span class="route-tag">SOURCE</span>` : ""}
        ${t.target ? `<span class="route-tag">TARGET</span>` : ""}
      </div>
      <div class="result-actions">
        ${t.source ? `<button type="button" class="btn btn-secondary btn-small"
          data-format-source="${esc(t.formatId)}" data-quick-source="${esc(t.key)}">As source</button>` : ""}
        ${t.target ? `<button type="button" class="btn btn-secondary btn-small"
          data-format-target="${esc(t.formatId)}" data-quick-target="${esc(t.key)}">As target</button>` : ""}
      </div>
    </article>`).join("");
  grid.querySelectorAll("[data-format-source]").forEach((btn) =>
    btn.addEventListener("click", () => {
      $("convert-format").value = btn.dataset.formatSource;
      $("import-format").value = btn.dataset.formatSource;
      $("transfer-from").value = btn.dataset.formatSource;
      setQuickSource(btn.dataset.quickSource);
      toast(`${variant(btn.dataset.quickSource).label} set as a source.`);
    }));
  grid.querySelectorAll("[data-format-target]").forEach((btn) =>
    btn.addEventListener("click", () => {
      $("convert-to").value = btn.dataset.formatTarget;
      $("import-to").value = btn.dataset.formatTarget;
      $("transfer-to").value = btn.dataset.formatTarget;
      setQuickTarget(btn.dataset.quickTarget);
      toast(`${variant(btn.dataset.quickTarget).label} set as a target.`);
    }));
}
$("formats-filter").addEventListener("input", (e) => renderFormats(e.target.value));

/* ---------------- settings & activity ---------------- */
$("btn-settings-save").addEventListener("click", () => {
  const value = $("settings-catalog-path").value.trim();
  try { localStorage.setItem("sessionMigrateConsole.catalogPath", value); } catch { /* ignore */ }
  renderCatalogRows([]);
  setCatalogStatus("Catalog database changed — use List all or Refresh catalog.");
  loadCatalogRoots();
  loadQuickSessions();
  toast(value ? "Catalog database setting saved in this browser." : "Using the default catalog database.");
});
$("btn-activity-clear").addEventListener("click", async () => {
  const confirmed = await openConfirm("Clear activity history?", "This only clears the log shown in this browser.", "Clear history");
  if (!confirmed) return;
  saveHistory([]);
  renderHistory();
  toast("Activity history cleared.");
});

/* ---------------- theme & sidebar ---------------- */
const THEME_KEY = "sessionMigrateConsole.theme";
const SIDEBAR_KEY = "sessionMigrateConsole.sidebarCollapsed";
const THEME_ORDER = ["system", "light", "dark"];
const THEME_ICONS = { system: "i-monitor", light: "i-sun", dark: "i-moon" };
let themePreference = "system";
const darkMedia = window.matchMedia("(prefers-color-scheme: dark)");

function applyTheme(preference, { persist = true } = {}) {
  themePreference = THEME_ORDER.includes(preference) ? preference : "system";
  const dark = themePreference === "dark" ||
    (themePreference === "system" && darkMedia.matches);
  document.documentElement.dataset.theme = dark ? "dark" : "light";
  document.documentElement.dataset.themePreference = themePreference;
  if (persist) {
    try { localStorage.setItem(THEME_KEY, themePreference); } catch { /* ignore */ }
  }
  $("theme-icon-use")?.setAttribute("href", `#${THEME_ICONS[themePreference]}`);
  const button = $("theme-toggle");
  if (button) {
    button.title = `Theme: ${themePreference}`;
    button.setAttribute("aria-label", `Theme: ${themePreference}`);
  }
}
$("theme-toggle")?.addEventListener("click", () => {
  const next = THEME_ORDER[(THEME_ORDER.indexOf(themePreference) + 1) % THEME_ORDER.length];
  applyTheme(next);
});
darkMedia.addEventListener("change", () => {
  if (themePreference === "system") applyTheme("system", { persist: false });
});

function setSidebarCollapsed(collapsed) {
  $("app").classList.toggle("is-collapsed", collapsed);
  const button = $("btn-sidebar-toggle");
  if (button) {
    button.setAttribute("aria-expanded", String(!collapsed));
    button.title = collapsed ? "Expand sidebar" : "Collapse sidebar";
    button.setAttribute("aria-label", button.title);
  }
  try { localStorage.setItem(SIDEBAR_KEY, collapsed ? "1" : "0"); } catch { /* ignore */ }
}
$("btn-sidebar-toggle")?.addEventListener("click", () =>
  setSidebarCollapsed(!$("app").classList.contains("is-collapsed")));

function setMobileSidebar(open) {
  $("sidebar").classList.toggle("is-open", open);
  $("sidebar-backdrop").hidden = !open;
  $("btn-sidebar-mobile")?.setAttribute("aria-expanded", String(open));
}
$("btn-sidebar-mobile")?.addEventListener("click", () =>
  setMobileSidebar(!$("sidebar").classList.contains("is-open")));
$("sidebar-backdrop")?.addEventListener("click", () => setMobileSidebar(false));

document.addEventListener("keydown", (event) => {
  if (event.key !== "Escape") return;
  if (!$("conversation-modal").hidden) { closeConversation(); return; }
  if ($("sidebar").classList.contains("is-open")) setMobileSidebar(false);
});

/* ---------------- init ---------------- */
(function init() {
  let savedCatalog = "";
  let savedTheme = "system";
  let savedSidebar = "0";
  try {
    savedCatalog = localStorage.getItem("sessionMigrateConsole.catalogPath") || "";
    savedTheme = localStorage.getItem(THEME_KEY) || "system";
    savedSidebar = localStorage.getItem(SIDEBAR_KEY) || "0";
  } catch { /* ignore */ }
  $("settings-catalog-path").value = savedCatalog;
  applyTheme(savedTheme, { persist: false });
  setSidebarCollapsed(savedSidebar === "1");
  setMobileSidebar(false);
  populateSelects(FALLBACK_FORMATS);
  renderHistory();
  setTransferMode("catalog_id");
  updateQuickSummary();

  fetch("/api/health")
    .then((r) => r.json())
    .then((health) => {
      if (!health.ok) throw new Error("unhealthy");
      $("engine-dot").className = "status-dot is-ok";
      $("engine-text").textContent = `Engine online · v${health.version}`;
      $("pill-version").textContent = `session-migrate v${health.version}`;
      if (Array.isArray(health.formats) && health.formats.length) populateSelects(health.formats);
    })
    .catch(() => {
      $("engine-dot").className = "status-dot is-bad";
      $("engine-text").textContent = "Engine unreachable — restart the dashboard server.";
      $("pill-version").textContent = "engine offline";
    });

  loadCatalogRoots();
  loadQuickSessions();
})();
