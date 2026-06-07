/* ══════════════════════════════════════════════
   ChatGPT Việt — Frontend App
   ══════════════════════════════════════════════ */

"use strict";

/* ── Globals ──────────────────────────────────── */
let currentSessionId = null;
let currentMode = "normal";
let isStreaming = false;
let pendingFile = null;
let sessions = [];

const MODE_LABELS = {
  normal: "Thông thường",
  translation: "Dịch thuật",
  code: "Lập trình"
};
const MODE_ICONS = { normal: "💬", translation: "🈯", code: "💻" };

/* ── Init ─────────────────────────────────────── */
document.addEventListener("DOMContentLoaded", () => {
  applyTheme(getSavedTheme());

  if (document.getElementById("app")) {
    initChatPage();
  }
});

/* ══════════════════════════════════════════════
   THEME
   ══════════════════════════════════════════════ */
function getSavedTheme() {
  return localStorage.getItem("theme") || "dark";
}
function applyTheme(theme) {
  document.documentElement.setAttribute("data-theme", theme);
  localStorage.setItem("theme", theme);
  const btn = document.getElementById("theme-toggle");
  if (btn) btn.textContent = theme === "dark" ? "☀️" : "🌙";
  const hlTheme = document.getElementById("hljs-theme");
  if (hlTheme) {
    hlTheme.href = theme === "dark"
      ? "https://cdnjs.cloudflare.com/ajax/libs/highlight.js/11.9.0/styles/github-dark.min.css"
      : "https://cdnjs.cloudflare.com/ajax/libs/highlight.js/11.9.0/styles/github.min.css";
  }
  const check = document.getElementById("theme-check");
  if (check) check.checked = theme === "light";
  const text = document.getElementById("theme-text");
  if (text) text.textContent = theme === "light" ? "Sáng" : "Tối";
}
function toggleTheme() {
  const current = getSavedTheme();
  applyTheme(current === "dark" ? "light" : "dark");
}

/* ══════════════════════════════════════════════
   CHAT PAGE
   ══════════════════════════════════════════════ */
function initChatPage() {
  loadSessions();
  setupEventListeners();
  marked.setOptions({
    highlight: (code, lang) => {
      if (lang && hljs.getLanguage(lang)) {
        return hljs.highlight(code, { language: lang }).value;
      }
      return hljs.highlightAuto(code).value;
    },
    breaks: true,
    gfm: true
  });
}

function setupEventListeners() {
  /* Theme */
  document.getElementById("theme-toggle").addEventListener("click", toggleTheme);

  /* Sidebar toggle */
  document.getElementById("sidebar-toggle").addEventListener("click", () => {
    const sidebar = document.getElementById("sidebar");
    const openBtn = document.getElementById("sidebar-open");
    sidebar.classList.add("collapsed");
    openBtn.style.display = "flex";
  });
  document.getElementById("sidebar-open").addEventListener("click", () => {
    const sidebar = document.getElementById("sidebar");
    const openBtn = document.getElementById("sidebar-open");
    sidebar.classList.remove("collapsed");
    openBtn.style.display = "none";
  });

  /* New chat */
  document.getElementById("new-chat-btn").addEventListener("click", createNewSession);

  /* Mode buttons */
  document.querySelectorAll(".mode-btn").forEach(btn => {
    btn.addEventListener("click", () => {
      const mode = btn.dataset.mode;
      setMode(mode);
    });
  });

  /* Send */
  document.getElementById("send-btn").addEventListener("click", sendMessage);
  document.getElementById("message-input").addEventListener("keydown", e => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      sendMessage();
    }
  });
  document.getElementById("message-input").addEventListener("input", autoResizeTextarea);

  /* File attach */
  document.getElementById("file-input").addEventListener("change", handleFileSelect);

  /* Search */
  document.getElementById("search-btn").addEventListener("click", () => {
    document.getElementById("search-panel").classList.toggle("hidden");
    if (!document.getElementById("search-panel").classList.contains("hidden")) {
      document.getElementById("search-input").focus();
    }
  });
  document.getElementById("search-close").addEventListener("click", () => {
    document.getElementById("search-panel").classList.add("hidden");
  });
  document.getElementById("search-submit").addEventListener("click", doSearch);
  document.getElementById("search-input").addEventListener("keydown", e => {
    if (e.key === "Enter") doSearch();
  });

  /* Export */
  document.getElementById("export-btn").addEventListener("click", () => {
    if (!currentSessionId) return alert("Chưa có cuộc trò chuyện nào.");
    document.getElementById("export-modal").classList.remove("hidden");
  });
  document.querySelectorAll(".export-opt").forEach(btn => {
    btn.addEventListener("click", () => {
      const fmt = btn.dataset.format;
      window.location.href = `/api/export/${currentSessionId}?format=${fmt}`;
      document.getElementById("export-modal").classList.add("hidden");
    });
  });

  /* Upload modal */
  document.getElementById("upload-btn").addEventListener("click", openUploadModal);
  document.getElementById("modal-file-input").addEventListener("change", handleModalFileUpload);
  setupDropZone(document.getElementById("drop-zone"), document.getElementById("modal-file-input"));

  /* Modals close */
  document.querySelectorAll(".modal-close").forEach(btn => {
    btn.addEventListener("click", () => btn.closest(".modal").classList.add("hidden"));
  });
  document.querySelectorAll(".modal").forEach(modal => {
    modal.addEventListener("click", e => { if (e.target === modal) modal.classList.add("hidden"); });
  });

  /* Welcome cards */
  document.querySelectorAll(".welcome-card").forEach(card => {
    card.addEventListener("click", () => {
      const prompt = card.dataset.prompt;
      document.getElementById("message-input").value = prompt;
      sendMessage();
    });
  });
}

function autoResizeTextarea() {
  const ta = document.getElementById("message-input");
  ta.style.height = "auto";
  ta.style.height = Math.min(ta.scrollHeight, 200) + "px";
  const len = ta.value.length;
  const counter = document.getElementById("char-count");
  counter.textContent = len > 100 ? `${len} ký tự` : "";
  counter.classList.toggle("warn", len > 3000);
}

/* ── Sessions ───────────────────────────────── */
async function loadSessions() {
  const res = await fetch("/api/sessions");
  sessions = await res.json();
  renderSessionsList();
  if (sessions.length > 0) {
    selectSession(sessions[0]);
  }
}

function renderSessionsList() {
  const list = document.getElementById("sessions-list");
  if (sessions.length === 0) {
    list.innerHTML = '<div style="padding:12px 16px;color:var(--text3);font-size:13px;">Chưa có cuộc trò chuyện</div>';
    return;
  }
  list.innerHTML = sessions.map(s => `
    <div class="session-item ${s.id === currentSessionId ? "active" : ""}" data-id="${s.id}">
      <span class="session-title" title="${escHtml(s.title)}">${escHtml(s.title)}</span>
      <span class="session-mode">${MODE_ICONS[s.mode] || ""}</span>
      <button class="session-delete" data-id="${s.id}" title="Xóa">✕</button>
    </div>
  `).join("");

  list.querySelectorAll(".session-item").forEach(el => {
    el.addEventListener("click", e => {
      if (e.target.classList.contains("session-delete")) return;
      const id = el.dataset.id;
      const session = sessions.find(s => s.id === id);
      if (session) selectSession(session);
    });
  });
  list.querySelectorAll(".session-delete").forEach(btn => {
    btn.addEventListener("click", async e => {
      e.stopPropagation();
      if (!confirm("Xóa cuộc trò chuyện này?")) return;
      await fetch(`/api/sessions/${btn.dataset.id}`, { method: "DELETE" });
      sessions = sessions.filter(s => s.id !== btn.dataset.id);
      if (currentSessionId === btn.dataset.id) {
        currentSessionId = null;
        document.getElementById("messages-list").innerHTML = "";
        document.getElementById("welcome-screen").classList.remove("hidden");
        document.getElementById("session-title").textContent = "ChatGPT Việt";
      }
      renderSessionsList();
    });
  });
}

async function createNewSession() {
  const res = await fetch("/api/sessions", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ mode: currentMode, title: "New Chat" })
  });
  const session = await res.json();
  sessions.unshift(session);
  renderSessionsList();
  selectSession(session);
}

async function selectSession(session) {
  currentSessionId = session.id;
  setMode(session.mode, false);
  document.getElementById("session-title").textContent = session.title === "New Chat" ? "New Chat" : session.title;

  const res = await fetch(`/api/sessions/${session.id}/messages`);
  const messages = await res.json();

  const msgList = document.getElementById("messages-list");
  const welcome = document.getElementById("welcome-screen");

  msgList.innerHTML = "";
  if (messages.length === 0) {
    welcome.classList.remove("hidden");
  } else {
    welcome.classList.add("hidden");
    messages.forEach(m => appendMessage(m.role, m.content));
  }
  scrollToBottom();
  renderSessionsList();
}

/* ── Mode ───────────────────────────────────── */
function setMode(mode, updateSession = true) {
  currentMode = mode;
  document.querySelectorAll(".mode-btn").forEach(btn => {
    btn.classList.toggle("active", btn.dataset.mode === mode);
  });
  const badge = document.getElementById("mode-badge");
  if (badge) badge.textContent = MODE_LABELS[mode] || mode;

  if (updateSession && currentSessionId) {
    fetch(`/api/sessions/${currentSessionId}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ mode })
    }).then(() => loadSessions());
  }
}

/* ── Chat ───────────────────────────────────── */
async function sendMessage() {
  const input = document.getElementById("message-input");
  let message = input.value.trim();
  if (!message || isStreaming) return;

  // If no session, create one
  if (!currentSessionId) {
    const res = await fetch("/api/sessions", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ mode: currentMode, title: "New Chat" })
    });
    const session = await res.json();
    sessions.unshift(session);
    currentSessionId = session.id;
  }

  // Handle pending file
  if (pendingFile) {
    const fd = new FormData();
    fd.append("file", pendingFile);
    const uploadRes = await fetch("/api/upload", { method: "POST", body: fd });
    if (uploadRes.ok) {
      const doc = await uploadRes.json();
      message = `[Đã tải lên: ${doc.filename}]\n${message}`;
    }
    clearPendingFile();
  }

  // Hide welcome
  document.getElementById("welcome-screen").classList.add("hidden");

  // Display user message
  appendMessage("user", message);
  input.value = "";
  input.style.height = "auto";
  scrollToBottom();

  // Create AI message placeholder
  const aiId = "ai-" + Date.now();
  const aiEl = appendMessage("assistant", "", aiId);
  aiEl.querySelector(".msg-content").classList.add("typing-cursor");

  isStreaming = true;
  document.getElementById("send-btn").disabled = true;

  let fullText = "";
  try {
    const response = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ session_id: currentSessionId, message, mode: currentMode })
    });

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";

    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const parts = buffer.split("\n\n");
      buffer = parts.pop();
      for (const part of parts) {
        if (!part.startsWith("data: ")) continue;
        try {
          const payload = JSON.parse(part.slice(6));
          if (payload.error) { fullText += `\n\n❌ Lỗi: ${payload.error}`; }
          else if (payload.content) { fullText += payload.content; }
          else if (payload.done) {
            if (payload.cache_hit) window._lastCacheHit = payload.similarity;
            break;
          }
        } catch {}
      }
      renderStreamingMessage(aiEl, fullText);
    }
  } catch (err) {
    fullText = `❌ Lỗi kết nối: ${err.message}`;
    renderStreamingMessage(aiEl, fullText);
  }

  aiEl.querySelector(".msg-content").classList.remove("typing-cursor");

  // Show cache-hit badge if served from Translation Memory
  if (window._lastCacheHit) {
    const badge = document.createElement("div");
    badge.className = "tm-cache-badge";
    badge.innerHTML = `💾 Từ bộ nhớ dịch thuật <span class="tm-similarity">${window._lastCacheHit}% tương đồng</span>`;
    aiEl.querySelector(".msg-content").appendChild(badge);
    window._lastCacheHit = null;
  }

  isStreaming = false;
  document.getElementById("send-btn").disabled = false;

  // Refresh session title
  await fetch("/api/sessions").then(r => r.json()).then(s => {
    sessions = s;
    const cur = s.find(x => x.id === currentSessionId);
    if (cur) {
      document.getElementById("session-title").textContent = cur.title;
    }
    renderSessionsList();
  });

  scrollToBottom();
}

function appendMessage(role, content, id) {
  const list = document.getElementById("messages-list");
  const div = document.createElement("div");
  div.className = `message ${role}`;
  if (id) div.id = id;
  const avatarContent = role === "user" ? "B" : "🤖";
  div.innerHTML = `
    <div class="msg-avatar">${avatarContent}</div>
    <div class="msg-content">${content ? renderMarkdown(content) : ""}</div>
  `;
  list.appendChild(div);
  return div;
}

function renderStreamingMessage(el, text) {
  const content = el.querySelector(".msg-content");
  content.innerHTML = renderMarkdown(text);
  addCopyButtons(content);
  scrollToBottom();
}

function renderMarkdown(text) {
  if (typeof marked === "undefined") return escHtml(text).replace(/\n/g, "<br>");
  try {
    const html = marked.parse(text);
    return html;
  } catch {
    return escHtml(text).replace(/\n/g, "<br>");
  }
}

function addCopyButtons(container) {
  container.querySelectorAll("pre").forEach(pre => {
    if (pre.querySelector(".copy-code-btn")) return;
    const btn = document.createElement("button");
    btn.className = "copy-code-btn";
    btn.textContent = "Sao chép";
    btn.addEventListener("click", () => {
      const code = pre.querySelector("code");
      navigator.clipboard.writeText(code ? code.textContent : pre.textContent);
      btn.textContent = "✓ Đã sao chép";
      setTimeout(() => { btn.textContent = "Sao chép"; }, 2000);
    });
    pre.appendChild(btn);
  });
  if (typeof hljs !== "undefined") {
    container.querySelectorAll("pre code").forEach(el => hljs.highlightElement(el));
  }
}

function scrollToBottom() {
  const container = document.getElementById("chat-container");
  if (container) container.scrollTop = container.scrollHeight;
}

/* ── File handling ──────────────────────────── */
function handleFileSelect(e) {
  const file = e.target.files[0];
  if (!file) return;
  pendingFile = file;
  const preview = document.getElementById("file-preview");
  preview.classList.remove("hidden");
  preview.innerHTML = `
    <span>📎</span>
    <span class="file-preview-name">${escHtml(file.name)}</span>
    <span class="file-preview-remove" title="Bỏ file">✕</span>
  `;
  preview.querySelector(".file-preview-remove").addEventListener("click", clearPendingFile);
}
function clearPendingFile() {
  pendingFile = null;
  document.getElementById("file-preview").classList.add("hidden");
  document.getElementById("file-input").value = "";
}

/* ── Upload modal ───────────────────────────── */
async function openUploadModal() {
  document.getElementById("upload-modal").classList.remove("hidden");
  await loadDocumentsInModal();
}

async function loadDocumentsInModal() {
  const res = await fetch("/api/documents");
  const docs = await res.json();
  const list = document.getElementById("documents-list");
  renderDocList(list, docs, loadDocumentsInModal);
}

async function handleModalFileUpload(e) {
  const files = Array.from(e.target.files);
  for (const file of files) {
    const fd = new FormData();
    fd.append("file", file);
    await fetch("/api/upload", { method: "POST", body: fd });
  }
  await loadDocumentsInModal();
}

function setupDropZone(zone, input) {
  zone.addEventListener("dragover", e => { e.preventDefault(); zone.classList.add("drag-over"); });
  zone.addEventListener("dragleave", () => zone.classList.remove("drag-over"));
  zone.addEventListener("drop", async e => {
    e.preventDefault();
    zone.classList.remove("drag-over");
    const files = Array.from(e.dataTransfer.files);
    for (const file of files) {
      if (!["txt", "srt", "md"].includes(file.name.split(".").pop().toLowerCase())) continue;
      const fd = new FormData();
      fd.append("file", file);
      await fetch("/api/upload", { method: "POST", body: fd });
    }
    await loadDocumentsInModal();
  });
}

/* ── Search ─────────────────────────────────── */
async function doSearch() {
  const query = document.getElementById("search-input").value.trim();
  if (!query) return;
  const res = await fetch("/api/search", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ query })
  });
  const data = await res.json();
  const container = document.getElementById("search-results");
  if (!data.results || data.results.length === 0) {
    container.innerHTML = `<div style="color:var(--text3);font-size:13px;">Không tìm thấy kết quả cho "${escHtml(query)}"</div>`;
    return;
  }
  container.innerHTML = data.results.map(r => `
    <div class="search-result-item">
      <div class="search-result-file">📄 ${escHtml(r.filename)} — ${r.total_matches} kết quả</div>
      ${r.matches.map(m => `<div class="search-result-text">${escHtml(m)}</div>`).join('<hr style="border-color:var(--border);margin:6px 0">')}
    </div>
  `).join("");
}

/* ── Helpers ─────────────────────────────────── */
function renderDocList(container, docs, refreshFn) {
  if (!docs.length) {
    container.innerHTML = '<div style="color:var(--text3);font-size:13px;padding:8px 0;">Chưa có tài liệu nào</div>';
    return;
  }
  const fileIcons = { txt: "📄", srt: "🎬", md: "📝" };
  container.innerHTML = docs.map(d => `
    <div class="doc-item">
      <span class="doc-icon">${fileIcons[d.file_type] || "📄"}</span>
      <div class="doc-info">
        <div class="doc-name" title="${escHtml(d.filename)}">${escHtml(d.filename)}</div>
        <div class="doc-meta">${d.file_type.toUpperCase()} · ${formatBytes(d.size)} · ${formatDate(d.created_at)}</div>
      </div>
      <button class="doc-delete" data-id="${d.id}" title="Xóa">🗑️</button>
    </div>
  `).join("");
  container.querySelectorAll(".doc-delete").forEach(btn => {
    btn.addEventListener("click", async () => {
      await fetch(`/api/documents/${btn.dataset.id}`, { method: "DELETE" });
      if (refreshFn) refreshFn();
    });
  });
}

function escHtml(str) {
  if (!str) return "";
  return String(str).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
}
function formatBytes(b) {
  if (b < 1024) return b + " B";
  if (b < 1024 * 1024) return (b / 1024).toFixed(1) + " KB";
  return (b / 1024 / 1024).toFixed(1) + " MB";
}
function formatDate(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  return d.toLocaleDateString("vi-VN");
}

/* ══════════════════════════════════════════════
   SETTINGS PAGE
   ══════════════════════════════════════════════ */
function initSettingsPage() {
  applyTheme(getSavedTheme());
  setupSettingsTheme();
  loadSettingsData();

  document.getElementById("theme-toggle").addEventListener("click", () => {
    toggleTheme();
    setupSettingsTheme();
  });

  document.getElementById("add-memory-btn").addEventListener("click", addMemory);
  document.getElementById("clear-memory-btn").addEventListener("click", async () => {
    if (!confirm("Xóa toàn bộ bộ nhớ AI?")) return;
    await fetch("/api/memory/clear", { method: "POST" });
    loadMemoryList();
  });

  document.getElementById("settings-file-input").addEventListener("change", async e => {
    const files = Array.from(e.target.files);
    for (const file of files) {
      const fd = new FormData();
      fd.append("file", file);
      await fetch("/api/upload", { method: "POST", body: fd });
    }
    loadSettingsDocs();
  });

  document.getElementById("clear-history-btn").addEventListener("click", async () => {
    if (!confirm("Xóa TOÀN BỘ lịch sử chat? Hành động này không thể hoàn tác!")) return;
    const sessions = await fetch("/api/sessions").then(r => r.json());
    for (const s of sessions) {
      await fetch(`/api/sessions/${s.id}`, { method: "DELETE" });
    }
    alert("Đã xóa toàn bộ lịch sử.");
  });

  document.getElementById("save-settings-btn").addEventListener("click", async () => {
    const mode = document.getElementById("default-mode").value;
    const theme = getSavedTheme();
    await fetch("/api/settings", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ default_mode: mode, theme })
    });
    const status = document.getElementById("save-status");
    status.textContent = "✓ Đã lưu!";
    setTimeout(() => { status.textContent = ""; }, 2000);
  });
}

function setupSettingsTheme() {
  const theme = getSavedTheme();
  const check = document.getElementById("theme-check");
  if (check) {
    check.checked = theme === "light";
    check.addEventListener("change", () => {
      applyTheme(check.checked ? "light" : "dark");
    });
  }
  const text = document.getElementById("theme-text");
  if (text) text.textContent = theme === "light" ? "Sáng" : "Tối";
}

async function loadSettingsData() {
  const settings = await fetch("/api/settings").then(r => r.json());
  const modeSelect = document.getElementById("default-mode");
  if (modeSelect && settings.default_mode) {
    modeSelect.value = settings.default_mode;
  }
  loadMemoryList();
  loadSettingsDocs();
}

async function loadMemoryList() {
  const memories = await fetch("/api/memory").then(r => r.json());
  const list = document.getElementById("memory-list");
  if (!list) return;
  if (!memories.length) {
    list.innerHTML = '<div style="color:var(--text3);font-size:13px;">Chưa có thông tin ghi nhớ nào</div>';
    return;
  }
  list.innerHTML = memories.map(m => `
    <div class="memory-item">
      <span class="memory-key">${escHtml(m.key)}</span>
      <span class="memory-val">${escHtml(m.value)}</span>
      <button class="memory-del" data-id="${m.id}" title="Xóa">✕</button>
    </div>
  `).join("");
  list.querySelectorAll(".memory-del").forEach(btn => {
    btn.addEventListener("click", async () => {
      await fetch(`/api/memory/${btn.dataset.id}`, { method: "DELETE" });
      loadMemoryList();
    });
  });
}

async function addMemory() {
  const key = document.getElementById("mem-key").value.trim();
  const value = document.getElementById("mem-value").value.trim();
  if (!key || !value) return alert("Vui lòng nhập đầy đủ thông tin.");
  await fetch("/api/memory", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ key, value })
  });
  document.getElementById("mem-key").value = "";
  document.getElementById("mem-value").value = "";
  loadMemoryList();
}

async function loadSettingsDocs() {
  const docs = await fetch("/api/documents").then(r => r.json());
  const list = document.getElementById("settings-docs-list");
  if (!list) return;
  renderDocList(list, docs, loadSettingsDocs);
}

/* ══════════════════════════════════════════════
   ADMIN PAGE
   ══════════════════════════════════════════════ */
function initAdminPage() {
  applyTheme(getSavedTheme());
  document.getElementById("theme-toggle").addEventListener("click", () => { toggleTheme(); });

  loadAdminStats();
  loadAdminMemory();
  loadAdminSessions();
  loadAdminDocs();

  document.getElementById("refresh-memory").addEventListener("click", loadAdminMemory);
  document.getElementById("refresh-sessions").addEventListener("click", loadAdminSessions);
  document.getElementById("refresh-docs").addEventListener("click", loadAdminDocs);

  document.getElementById("admin-add-memory").addEventListener("click", async () => {
    const key = document.getElementById("admin-mem-key").value.trim();
    const value = document.getElementById("admin-mem-value").value.trim();
    if (!key || !value) return alert("Vui lòng nhập đầy đủ.");
    await fetch("/api/memory", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ key, value })
    });
    document.getElementById("admin-mem-key").value = "";
    document.getElementById("admin-mem-value").value = "";
    loadAdminMemory();
    loadAdminStats();
  });

  document.getElementById("clear-all-memory").addEventListener("click", async () => {
    if (!confirm("Xóa TOÀN BỘ bộ nhớ AI?")) return;
    await fetch("/api/memory/clear", { method: "POST" });
    loadAdminMemory();
    loadAdminStats();
  });
}

async function loadAdminStats() {
  const stats = await fetch("/api/stats").then(r => r.json());
  document.getElementById("stat-sessions").textContent = stats.sessions;
  document.getElementById("stat-messages").textContent = stats.messages;
  document.getElementById("stat-memories").textContent = stats.memories;
  document.getElementById("stat-documents").textContent = stats.documents;
}

async function loadAdminMemory() {
  const memories = await fetch("/api/memory").then(r => r.json());
  const tbody = document.getElementById("memory-tbody");
  if (!memories.length) {
    tbody.innerHTML = '<tr><td colspan="5" style="color:var(--text3)">Chưa có dữ liệu</td></tr>';
    return;
  }
  tbody.innerHTML = memories.map((m, i) => `
    <tr>
      <td>${i + 1}</td>
      <td><strong>${escHtml(m.key)}</strong></td>
      <td>${escHtml(m.value)}</td>
      <td>${formatDate(m.updated_at)}</td>
      <td><button data-id="${m.id}" class="mem-del-btn">Xóa</button></td>
    </tr>
  `).join("");
  tbody.querySelectorAll(".mem-del-btn").forEach(btn => {
    btn.addEventListener("click", async () => {
      await fetch(`/api/memory/${btn.dataset.id}`, { method: "DELETE" });
      loadAdminMemory();
      loadAdminStats();
    });
  });
}

async function loadAdminSessions() {
  const sessions = await fetch("/api/sessions").then(r => r.json());
  const tbody = document.getElementById("sessions-tbody");
  if (!sessions.length) {
    tbody.innerHTML = '<tr><td colspan="5" style="color:var(--text3)">Chưa có phiên chat</td></tr>';
    return;
  }
  tbody.innerHTML = sessions.map(s => `
    <tr>
      <td style="font-family:monospace;font-size:11px">${escHtml(s.id.slice(0, 8))}…</td>
      <td>${escHtml(s.title)}</td>
      <td>${MODE_ICONS[s.mode] || ""} ${escHtml(s.mode)}</td>
      <td>${formatDate(s.updated_at)}</td>
      <td><button data-id="${s.id}" class="sess-del-btn">Xóa</button></td>
    </tr>
  `).join("");
  tbody.querySelectorAll(".sess-del-btn").forEach(btn => {
    btn.addEventListener("click", async () => {
      if (!confirm("Xóa phiên này và toàn bộ tin nhắn?")) return;
      await fetch(`/api/sessions/${btn.dataset.id}`, { method: "DELETE" });
      loadAdminSessions();
      loadAdminStats();
    });
  });
}

async function loadAdminDocs() {
  const docs = await fetch("/api/documents").then(r => r.json());
  const tbody = document.getElementById("docs-tbody");
  if (!docs.length) {
    tbody.innerHTML = '<tr><td colspan="6" style="color:var(--text3)">Chưa có tài liệu</td></tr>';
    return;
  }
  tbody.innerHTML = docs.map((d, i) => `
    <tr>
      <td>${i + 1}</td>
      <td>${escHtml(d.filename)}</td>
      <td>${d.file_type.toUpperCase()}</td>
      <td>${formatBytes(d.size)}</td>
      <td>${formatDate(d.created_at)}</td>
      <td><button data-id="${d.id}" class="doc-del-btn">Xóa</button></td>
    </tr>
  `).join("");
  tbody.querySelectorAll(".doc-del-btn").forEach(btn => {
    btn.addEventListener("click", async () => {
      await fetch(`/api/documents/${btn.dataset.id}`, { method: "DELETE" });
      loadAdminDocs();
      loadAdminStats();
    });
  });
}
