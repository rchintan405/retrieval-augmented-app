"use strict";

// Change this if the backend runs on a different host/port.
const API_BASE = "http://localhost:8000";

// Mirrors app/config.py defaults. Client-side checks here are just fast UX
// feedback — the server enforces these for real regardless of what the
// browser does.
const MAX_UPLOAD_MB = 20;
const ALLOWED_EXTENSIONS = ["pdf", "docx", "csv"];

const POLL_INTERVAL_MS = 1500;
const TOKEN_KEY = "rag_auth_token";
const USERNAME_KEY = "rag_auth_username";

// ---------- DOM references ----------

const authOverlay = document.getElementById("auth-overlay");
const loginForm = document.getElementById("login-form");
const loginUsername = document.getElementById("login-username");
const loginPassword = document.getElementById("login-password");
const loginSubmitBtn = document.getElementById("login-submit-btn");
const loginError = document.getElementById("login-error");

const topbarUser = document.getElementById("topbar-user");
const userAvatar = document.getElementById("user-avatar");
const userName = document.getElementById("user-name");
const logoutButton = document.getElementById("logout-button");
const mainLayout = document.getElementById("main-layout");

const dropzone = document.getElementById("dropzone");
const fileInput = document.getElementById("file-input");
const documentList = document.getElementById("document-list");
const documentsEmptyHint = document.getElementById("documents-empty-hint");
const clearButton = document.getElementById("clear-button");

const queryForm = document.getElementById("query-form");
const questionInput = document.getElementById("question-input");
const askButton = document.getElementById("ask-button");
const statusLine = document.getElementById("status-line");
const results = document.getElementById("results");
const answerBox = document.getElementById("answer-box");
const chunkList = document.getElementById("chunk-list");

// ================== Auth Management ==================

function getToken() {
  return localStorage.getItem(TOKEN_KEY);
}

function setToken(token, username) {
  localStorage.setItem(TOKEN_KEY, token);
  localStorage.setItem(USERNAME_KEY, username);
}

function clearToken() {
  localStorage.removeItem(TOKEN_KEY);
  localStorage.removeItem(USERNAME_KEY);
}

function getAuthHeaders(customHeaders = {}) {
  const token = getToken();
  const headers = { ...customHeaders };
  if (token) {
    headers["Authorization"] = `Bearer ${token}`;
  }
  return headers;
}

function showLoginModal(errorMessage = "") {
  authOverlay.hidden = false;
  mainLayout.hidden = true;
  topbarUser.hidden = true;
  if (errorMessage) {
    loginError.textContent = errorMessage;
    loginError.hidden = false;
  } else {
    loginError.textContent = "";
    loginError.hidden = true;
  }
  loginUsername.focus();
}

function hideLoginModal() {
  authOverlay.hidden = true;
  mainLayout.hidden = false;
  topbarUser.hidden = false;
  loginError.textContent = "";
  loginError.hidden = true;
  loginForm.reset();
}

function updateAuthUI(user) {
  if (user && user.username) {
    userName.textContent = user.username;
    userAvatar.textContent = user.username.charAt(0).toUpperCase();
    hideLoginModal();
  } else {
    showLoginModal();
  }
}

async function checkAuthStatus() {
  const token = getToken();
  if (!token) {
    showLoginModal();
    return false;
  }

  try {
    const response = await fetch(`${API_BASE}/auth/me`, {
      headers: getAuthHeaders(),
    });
    if (!response.ok) {
      clearToken();
      showLoginModal("Session expired. Please sign in again.");
      return false;
    }
    const user = await response.json();
    updateAuthUI(user);
    refreshDocuments().catch((err) => {
      documentsEmptyHint.textContent = `Could not load documents: ${err.message}`;
      documentsEmptyHint.hidden = false;
    });
    return true;
  } catch (err) {
    clearToken();
    showLoginModal("Unable to connect to server. Please try again.");
    return false;
  }
}

async function handleLogin(event) {
  event.preventDefault();
  const username = loginUsername.value.trim();
  const password = loginPassword.value;

  if (!username || !password) return;

  loginSubmitBtn.disabled = true;
  const btnText = loginSubmitBtn.querySelector(".btn-text");
  const btnLoader = loginSubmitBtn.querySelector(".btn-loader");
  if (btnText) btnText.textContent = "Signing in…";
  if (btnLoader) btnLoader.hidden = false;
  loginError.hidden = true;

  try {
    const response = await fetch(`${API_BASE}/auth/login`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ username, password }),
    });

    const data = await response.json().catch(() => ({}));

    if (!response.ok) {
      throw new Error(data.detail || `Login failed (${response.status})`);
    }

    setToken(data.access_token, data.username);
    updateAuthUI({ username: data.username });

    refreshDocuments().catch((err) => {
      documentsEmptyHint.textContent = `Could not load documents: ${err.message}`;
      documentsEmptyHint.hidden = false;
    });
  } catch (err) {
    loginError.textContent = err.message || "Failed to sign in.";
    loginError.hidden = false;
  } finally {
    loginSubmitBtn.disabled = false;
    if (btnText) btnText.textContent = "Sign In";
    if (btnLoader) btnLoader.hidden = true;
  }
}

function handleLogout() {
  if (pollHandle) {
    clearTimeout(pollHandle);
    pollHandle = null;
  }
  clearToken();
  resetQueryUI();
  documentList.querySelectorAll(".document-row").forEach((el) => el.remove());
  documentsEmptyHint.hidden = false;
  showLoginModal();
}

// ================== Documents ==================

let pollHandle = null;

async function fetchDocuments() {
  const response = await fetch(`${API_BASE}/documents`, {
    headers: getAuthHeaders(),
  });
  if (response.status === 401) {
    handleLogout();
    throw new Error("Unauthorized");
  }
  if (!response.ok) throw new Error(`Failed to load documents (${response.status})`);
  return response.json();
}

function locationLabel(doc_or_chunk) {
  if (doc_or_chunk.page_number != null) return `page ${doc_or_chunk.page_number}`;
  if (doc_or_chunk.row_range) return `rows ${doc_or_chunk.row_range}`;
  if (doc_or_chunk.section) return doc_or_chunk.section;
  return "document";
}

function renderDocuments(docs) {
  documentList.querySelectorAll(".document-row").forEach((el) => el.remove());
  documentsEmptyHint.hidden = docs.length > 0;

  for (const doc of docs) {
    const li = document.createElement("li");
    li.className = "document-row";

    const info = document.createElement("div");
    info.className = "document-info";

    const filename = document.createElement("div");
    filename.className = "document-filename";
    filename.textContent = doc.filename;
    filename.title = doc.filename;
    info.appendChild(filename);

    const meta = document.createElement("div");
    meta.className = "document-meta";
    meta.textContent = doc.file_type.toUpperCase();
    info.appendChild(meta);

    if (doc.status === "failed" && doc.error_message) {
      const error = document.createElement("div");
      error.className = "document-error";
      error.textContent = doc.error_message;
      error.title = doc.error_message; // clamped to 2 lines in CSS; full text on hover
      info.appendChild(error);
    }

    const badge = document.createElement("span");
    badge.className = `badge badge-${doc.status}`;
    badge.textContent = doc.status;

    const viewButton = document.createElement("button");
    viewButton.className = "view-button";
    viewButton.type = "button";
    viewButton.setAttribute("aria-label", `View ${doc.filename}`);
    viewButton.title = "View original file in a new tab";
    viewButton.textContent = "👁";
    viewButton.addEventListener("click", () => viewDocument(doc));

    const deleteButton = document.createElement("button");
    deleteButton.className = "delete-button";
    deleteButton.type = "button";
    deleteButton.setAttribute("aria-label", `Delete ${doc.filename}`);
    deleteButton.textContent = "✕";
    deleteButton.addEventListener("click", () => deleteDocument(doc.id));

    li.appendChild(info);
    li.appendChild(badge);
    li.appendChild(viewButton);
    li.appendChild(deleteButton);
    documentList.appendChild(li);
  }
}

async function refreshDocuments() {
  if (!getToken()) return [];
  const docs = await fetchDocuments();
  renderDocuments(docs);

  const stillProcessing = docs.some((d) => d.status === "processing");
  if (stillProcessing) {
    pollHandle = setTimeout(refreshDocuments, POLL_INTERVAL_MS);
  } else {
    pollHandle = null;
  }
  return docs;
}

function ensurePolling() {
  if (pollHandle === null) {
    pollHandle = setTimeout(refreshDocuments, POLL_INTERVAL_MS);
  }
}

async function deleteDocument(id) {
  try {
    const response = await fetch(`${API_BASE}/documents/${id}`, {
      method: "DELETE",
      headers: getAuthHeaders(),
    });
    if (response.status === 401) {
      handleLogout();
      return;
    }
    if (!response.ok && response.status !== 404) {
      throw new Error(`Delete failed (${response.status})`);
    }
    await refreshDocuments();
  } catch (err) {
    alert(`Could not delete document: ${err.message}`);
  }
}

async function viewDocument(doc) {
  const token = getToken();
  const tokenQuery = token ? `?token=${encodeURIComponent(token)}` : "";
  const url = `${API_BASE}/documents/${doc.id}/file${tokenQuery}`;
  try {
    // HEAD first so a missing file (e.g. uploaded before this feature
    // existed) shows a clear message instead of a bare browser 404 tab.
    const head = await fetch(url, {
      method: "HEAD",
      headers: getAuthHeaders(),
    });
    if (head.status === 401) {
      handleLogout();
      return;
    }
    if (!head.ok) {
      throw new Error(
        head.status === 404
          ? "Original file isn't available (it may have been uploaded before this feature was added)."
          : `Could not open file (${head.status}).`
      );
    }
    window.open(url, "_blank", "noopener,noreferrer");
  } catch (err) {
    alert(err.message || "Could not open file.");
  }
}

async function clearAllData() {
  const confirmed = confirm(
    "This deletes every uploaded document except sample_products.csv, and clears the current answer. Continue?"
  );
  if (!confirmed) return;

  clearButton.disabled = true;
  try {
    const response = await fetch(`${API_BASE}/documents/clear`, {
      method: "POST",
      headers: getAuthHeaders(),
    });
    if (response.status === 401) {
      handleLogout();
      return;
    }
    if (!response.ok) throw new Error(`Clear failed (${response.status})`);
    const result = await response.json();

    await refreshDocuments();
    resetQueryUI();
    setStatus(`Cleared ${result.deleted} document${result.deleted === 1 ? "" : "s"}.`);
  } catch (err) {
    alert(`Could not clear data: ${err.message}`);
  } finally {
    clearButton.disabled = false;
  }
}

function resetQueryUI() {
  results.hidden = true;
  answerBox.textContent = "";
  chunkList.innerHTML = "";
  questionInput.value = "";
  setStatus("");
}

async function uploadFile(file) {
  const ext = file.name.includes(".") ? file.name.split(".").pop().toLowerCase() : "";
  if (!ALLOWED_EXTENSIONS.includes(ext)) {
    alert(`Unsupported file type: .${ext || "unknown"}. Upload a PDF, DOCX, or CSV.`);
    return;
  }
  if (file.size > MAX_UPLOAD_MB * 1024 * 1024) {
    alert(`"${file.name}" is larger than the ${MAX_UPLOAD_MB}MB limit.`);
    return;
  }

  const formData = new FormData();
  formData.append("file", file);

  try {
    const response = await fetch(`${API_BASE}/documents`, {
      method: "POST",
      headers: getAuthHeaders(),
      body: formData,
    });
    if (response.status === 401) {
      handleLogout();
      return;
    }
    if (!response.ok) {
      const body = await response.json().catch(() => ({}));
      throw new Error(body.detail || `Upload failed (${response.status})`);
    }
    await refreshDocuments();
    ensurePolling();
  } catch (err) {
    alert(`Upload failed: ${err.message}`);
  }
}

function setupDropzone() {
  fileInput.addEventListener("change", () => {
    if (fileInput.files.length > 0) uploadFile(fileInput.files[0]);
    fileInput.value = "";
  });

  ["dragenter", "dragover"].forEach((eventName) => {
    dropzone.addEventListener(eventName, (e) => {
      e.preventDefault();
      dropzone.classList.add("dragover");
    });
  });

  ["dragleave", "drop"].forEach((eventName) => {
    dropzone.addEventListener(eventName, (e) => {
      e.preventDefault();
      dropzone.classList.remove("dragover");
    });
  });

  dropzone.addEventListener("drop", (e) => {
    const file = e.dataTransfer.files[0];
    if (file) uploadFile(file);
  });
}

// ================== Query / SSE ==================

// Parses one "event: X\ndata: Y\n\n" block. /query sends single-line JSON
// data payloads, so no multi-line "data:" accumulation is needed here.
function parseSseEvent(raw) {
  let event = "message";
  let data = "";
  for (const line of raw.split("\n")) {
    if (line.startsWith("event:")) event = line.slice(6).trim();
    else if (line.startsWith("data:")) data = line.slice(5).trim();
  }
  return { event, data };
}

async function streamQuery(question, handlers) {
  const response = await fetch(`${API_BASE}/query`, {
    method: "POST",
    headers: getAuthHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({ question }),
  });
  if (response.status === 401) {
    handleLogout();
    throw new Error("Authentication required. Please sign in again.");
  }
  if (!response.ok || !response.body) {
    throw new Error(`Request failed (${response.status})`);
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });

    let sepIndex;
    while ((sepIndex = buffer.indexOf("\n\n")) !== -1) {
      const rawEvent = buffer.slice(0, sepIndex);
      buffer = buffer.slice(sepIndex + 2);
      if (!rawEvent.trim()) continue;

      const { event, data } = parseSseEvent(rawEvent);
      const handler = handlers[event];
      if (handler && data) handler(JSON.parse(data));
    }
  }
}

function renderChunk(chunk) {
  const li = document.createElement("li");
  li.className = "chunk-card";
  li.id = `chunk-${chunk.chunk_id}`;

  const header = document.createElement("div");
  header.className = "chunk-header";

  const source = document.createElement("span");
  source.className = "chunk-source";
  const label = locationLabel(chunk);
  source.textContent = `${chunk.filename} — ${label}`;
  source.title = source.textContent;

  const score = document.createElement("span");
  score.className = "chunk-score";
  score.textContent = `${chunk.score}%`;

  header.appendChild(source);
  header.appendChild(score);

  const scoreBar = document.createElement("div");
  scoreBar.className = "score-bar";
  const scoreBarFill = document.createElement("div");
  scoreBarFill.className = "score-bar-fill";
  scoreBarFill.style.width = `${Math.max(0, Math.min(100, chunk.score))}%`;
  scoreBar.appendChild(scoreBarFill);

  const content = document.createElement("p");
  content.className = "chunk-content";
  const preview = chunk.content.length > 220;
  content.textContent = preview ? chunk.content.slice(0, 220) + "…" : chunk.content;

  li.appendChild(header);
  li.appendChild(scoreBar);
  li.appendChild(content);

  if (preview) {
    const toggle = document.createElement("button");
    toggle.type = "button";
    toggle.className = "chunk-toggle";
    toggle.textContent = "Show more";
    let expanded = false;
    toggle.addEventListener("click", () => {
      expanded = !expanded;
      content.textContent = expanded
        ? chunk.content
        : chunk.content.slice(0, 220) + "…";
      toggle.textContent = expanded ? "Show less" : "Show more";
    });
    li.appendChild(toggle);
  }

  chunkList.appendChild(li);
}

function markChunkCited(chunkId) {
  const card = document.getElementById(`chunk-${chunkId}`);
  if (card) card.classList.add("cited");
}

function flashChunk(chunkId) {
  const card = document.getElementById(`chunk-${chunkId}`);
  if (!card) return;
  card.scrollIntoView({ behavior: "smooth", block: "nearest" });
  card.classList.add("flash");
  setTimeout(() => card.classList.remove("flash"), 900);
}

function appendCitationMarker(citation) {
  const marker = document.createElement("button");
  marker.type = "button";
  marker.className = "citation-marker";
  marker.textContent = String(citation.index);
  if (citation.filename) {
    marker.title = `${citation.filename} — ${citation.location || "document"}`;
  }
  if (citation.chunk_id) {
    marker.addEventListener("click", () => flashChunk(citation.chunk_id));
    markChunkCited(citation.chunk_id);
  }
  answerBox.appendChild(marker);
}

function setStatus(text, isError = false) {
  statusLine.textContent = text;
  statusLine.classList.toggle("status-error", isError);
}

function typingIndicator() {
  const span = document.createElement("span");
  span.className = "typing-dots";
  span.innerHTML = "<span></span><span></span><span></span>";
  return span;
}

// Renders the error inside the answer box itself, not just in the status
// line above it — that's what makes "retrieved context is full but the
// answer is empty" self-explanatory instead of two disconnected signals.
function showAnswerError(message, stage) {
  answerBox.textContent = "";
  const box = document.createElement("div");
  box.className = "answer-error";

  const heading = document.createElement("strong");
  heading.textContent =
    stage === "generation"
      ? "Retrieved the context shown on the right, but couldn't generate an answer:"
      : "Couldn't search your documents:";
  box.appendChild(heading);

  const detail = document.createElement("div");
  detail.className = "answer-error-detail";
  detail.textContent = message;
  box.appendChild(detail);

  answerBox.appendChild(box);
}

async function handleQuerySubmit(event) {
  event.preventDefault();
  const question = questionInput.value.trim();
  if (!question) return;

  askButton.disabled = true;
  results.hidden = false;
  answerBox.textContent = "";
  chunkList.innerHTML = "";
  setStatus("Retrieving relevant context…");

  const indicator = typingIndicator();

  try {
    let firstToken = true;

    await streamQuery(question, {
      retrieval: (payload) => {
        for (const chunk of payload.chunks) renderChunk(chunk);
        if (payload.chunks.length === 0) {
          setStatus("No matching content found in your documents.");
        } else {
          setStatus("Generating answer…");
          answerBox.appendChild(indicator);
        }
      },
      token: (payload) => {
        if (firstToken) {
          indicator.remove();
          setStatus("");
          firstToken = false;
        }
        answerBox.appendChild(document.createTextNode(payload.text));
      },
      citation: (payload) => {
        appendCitationMarker(payload);
      },
      done: () => {
        indicator.remove();
        setStatus("");
      },
      error: (payload) => {
        indicator.remove();
        showAnswerError(payload.message, payload.stage);
        setStatus("");
      },
    });
  } catch (err) {
    indicator.remove();
    showAnswerError(err.message, "retrieval");
    setStatus("");
  } finally {
    askButton.disabled = false;
  }
}

// ================== Init ==================

setupDropzone();
loginForm.addEventListener("submit", handleLogin);
logoutButton.addEventListener("click", handleLogout);
queryForm.addEventListener("submit", handleQuerySubmit);
clearButton.addEventListener("click", clearAllData);

checkAuthStatus();
