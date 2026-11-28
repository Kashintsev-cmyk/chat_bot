"use strict";

const $ = (selector) => document.querySelector(selector);
const loginView = $("#login-view");
const chatView = $("#chat-view");
const loginError = $("#login-error");
const messageList = $("#messages");
const input = $("#message-input");
const sendButton = $("#send-button");
let csrfToken = "";

async function api(path, options = {}) {
  const headers = new Headers(options.headers || {});
  if (!(options.body instanceof FormData)) {
    headers.set("Content-Type", "application/json");
  }
  if (csrfToken) headers.set("X-CSRF-Token", csrfToken);

  const response = await fetch(path, {
    ...options,
    headers,
    credentials: "same-origin",
  });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.detail || "Ошибка запроса");
  return body;
}

function showLogin(error = "") {
  chatView.classList.add("hidden");
  $("#logout").classList.add("hidden");
  loginView.classList.remove("hidden");
  if (error) {
    loginError.textContent = error;
    loginError.classList.remove("hidden");
  }
}

function renderAssistantText(container, text) {
  const codeFence = /```([^\n`]*)\r?\n([\s\S]*?)```/g;
  let lastIndex = 0;
  let match;

  while ((match = codeFence.exec(text)) !== null) {
    if (match.index > lastIndex) {
      container.append(document.createTextNode(text.slice(lastIndex, match.index)));
    }

    const panel = document.createElement("section");
    panel.className = "code-panel";

    const toolbar = document.createElement("div");
    toolbar.className = "code-toolbar";

    const language = document.createElement("span");
    language.textContent = match[1].trim() || "КОД";

    const copy = document.createElement("button");
    copy.type = "button";
    copy.className = "copy-code";
    copy.textContent = "Копировать";
    const codeText = match[2];
    copy.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(codeText);
        copy.textContent = "Скопировано";
        window.setTimeout(() => { copy.textContent = "Копировать"; }, 1500);
      } catch {
        copy.textContent = "Не удалось скопировать";
      }
    });

    const pre = document.createElement("pre");
    const code = document.createElement("code");
    code.textContent = match[2];
    pre.append(code);
    toolbar.append(language, copy);
    panel.append(toolbar, pre);
    container.append(panel);
    lastIndex = codeFence.lastIndex;
  }

  if (lastIndex < text.length) {
    container.append(document.createTextNode(text.slice(lastIndex)));
  }
}

function addMessage(role, text) {
  const item = document.createElement("article");
  item.className = `message ${role}`;

  const label = document.createElement("div");
  label.className = "message-label";
  label.textContent = role === "user" ? "Вы" : "Ассистент";

  const content = document.createElement("div");
  if (role === "assistant") {
    renderAssistantText(content, text);
  } else {
    content.textContent = text;
  }

  item.append(label, content);
  messageList.append(item);
  messageList.scrollTop = messageList.scrollHeight;
}

async function loadHistory() {
  const data = await api("/api/history");
  $("#session-name").textContent = data.session_name || "Основная";
  $("#model-name").textContent = data.model || "";
  $("#input-tokens").textContent = Number(data.total_input_tokens || 0).toLocaleString("ru-RU");
  $("#cached-tokens").textContent = Number(data.total_cache_read_tokens || 0).toLocaleString("ru-RU");
  $("#output-tokens").textContent = Number(data.total_output_tokens || 0).toLocaleString("ru-RU");
  $("#session-cost").textContent = `${Number(data.total_cost_rub || 0).toFixed(2)} ₽`;
  messageList.replaceChildren();

  if (data.summary) {
    $("#summary").textContent =
      `Краткая память предыдущей истории:\n${data.summary}`;
    $("#summary").classList.remove("hidden");
  } else {
    $("#summary").classList.add("hidden");
  }

  for (const message of data.messages || []) {
    addMessage(message.role, message.content);
  }
}

async function loadModels(selectedModel) {
  const data = await api("/api/models");
  const select = $("#model-select");
  select.replaceChildren();

  for (const model of data.models || []) {
    const option = document.createElement("option");
    option.value = model.id;
    option.textContent = `${model.title} · ${model.tier}`;
    option.selected = model.id === selectedModel;
    select.append(option);
  }
}

async function loadSessions() {
  const data = await api("/api/sessions");
  const select = $("#session-select");
  select.replaceChildren();

  for (const session of data.sessions || []) {
    const option = document.createElement("option");
    option.value = session.id;
    option.textContent = session.name;
    option.selected = session.active;
    select.append(option);
  }
}

async function loadBalance() {
  const output = $("#routerai-balance");
  output.textContent = "—";
  try {
    const data = await api("/api/balance");
    output.textContent = Number(data.credits).toLocaleString("ru-RU", {
      maximumFractionDigits: 4,
    });
  } catch {
    output.textContent = "недоступен";
  }
}

async function enterChat() {
  await api("/api/me");
  const csrfCookie = document.cookie
    .split("; ")
    .find((part) => part.startsWith("chat_web_csrf="));
  csrfToken = csrfCookie ? csrfCookie.slice("chat_web_csrf=".length) : "";

  loginView.classList.add("hidden");
  chatView.classList.remove("hidden");
  $("#logout").classList.remove("hidden");
  await loadSessions();
  await loadHistory();
  await loadModels($("#model-name").textContent);
  await loadBalance();
  input.focus();
}

window.onTelegramAuth = async (user) => {
  try {
    loginError.classList.add("hidden");
    await api("/api/auth/telegram", {
      method: "POST",
      body: JSON.stringify({ data: user }),
    });
    await enterChat();
  } catch (error) {
    showLogin(error.message);
  }
};

async function init() {
  try {
    const config = await api("/api/config");
    const script = document.createElement("script");
    script.src = "https://telegram.org/js/telegram-widget.js?22";
    script.async = true;
    script.dataset.telegramLogin = config.bot_username;
    script.dataset.size = "large";
    script.dataset.radius = "12";
    script.dataset.requestAccess = "write";
    script.dataset.onauth = "onTelegramAuth(user)";
    $("#telegram-login").append(script);
  } catch (error) {
    showLogin(error.message);
    return;
  }

  try {
    await enterChat();
  } catch {
    showLogin();
  }
}

const fileInput = $("#file-input");
const selectedFile = $("#selected-file");

$("#attach-button").addEventListener("click", () => fileInput.click());

fileInput.addEventListener("change", () => {
  const files = Array.from(fileInput.files || []);
  selectedFile.textContent = files.length
    ? `Прикреплено файлов: ${files.length} · ${files.map((file) => file.name).join(", ")}`
    : "";
  selectedFile.classList.toggle("hidden", !files.length);
});

$("#chat-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const text = input.value.trim();
  const files = Array.from(fileInput.files || []);
  if ((!text && !files.length) || sendButton.disabled) return;

  const attachmentLabel = files.map((file) => `📎 ${file.name}`).join(", ");
  addMessage("user", [text, attachmentLabel].filter(Boolean).join("\\n"));
  input.value = "";
  input.style.height = "auto";
  sendButton.disabled = true;
  $("#status").textContent = "Модель готовит ответ…";

  try {
    let result;
    if (files.length) {
      const form = new FormData();
      for (const file of files) form.append("files", file);
      form.append("message_text", text);
      result = await api("/api/chat/upload", { method: "POST", body: form });
      fileInput.value = "";
      selectedFile.textContent = "";
      selectedFile.classList.add("hidden");
    } else {
      result = await api("/api/chat", {
        method: "POST",
        body: JSON.stringify({ message: text }),
      });
    }

    addMessage("assistant", result.text);
    const history = await api("/api/history");
    $("#input-tokens").textContent = Number(history.total_input_tokens || 0).toLocaleString("ru-RU");
    $("#cached-tokens").textContent = Number(history.total_cache_read_tokens || 0).toLocaleString("ru-RU");
    $("#output-tokens").textContent = Number(history.total_output_tokens || 0).toLocaleString("ru-RU");
    $("#session-cost").textContent = `${Number(history.total_cost_rub || 0).toFixed(2)} ₽`;

    for (const source of result.sources || []) {
      const link = document.createElement("a");
      link.href = source.url;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.textContent = source.title || source.url;
      messageList.append(link);
    }
  } catch (error) {
    $("#status").textContent = error.message;
  } finally {
    sendButton.disabled = false;
    if ($("#status").textContent === "Модель готовит ответ…") {
      $("#status").textContent = "";
    }
    input.focus();
  }
});

$("#export-session").addEventListener("click", async () => {
  try {
    const response = await fetch("/api/export", { credentials: "same-origin" });
    if (!response.ok) throw new Error("Не удалось скачать Markdown");
    const blob = await response.blob();
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = "session.md";
    link.click();
    URL.revokeObjectURL(url);
  } catch (error) {
    $("#status").textContent = error.message;
  }
});

$("#sessions-toggle").addEventListener("click", () => {
  $("#sessions-sidebar").classList.toggle("open");
});

$("#model-select").addEventListener("change", async (event) => {
  try {
    const result = await api("/api/model", {
      method: "POST",
      body: JSON.stringify({ model_id: event.target.value }),
    });
    $("#model-name").textContent = result.id;
  } catch (error) {
    $("#status").textContent = error.message;
    await loadHistory();
    await loadModels($("#model-name").textContent);
  }
});

$("#session-select").addEventListener("change", async (event) => {
  try {
    await api("/api/sessions/select", {
      method: "POST",
      body: JSON.stringify({ session_id: event.target.value }),
    });
    await loadHistory();
    $("#sessions-sidebar").classList.remove("open");
  } catch (error) {
    $("#status").textContent = error.message;
    await loadSessions();
  }
});

$("#rename-session").addEventListener("click", async () => {
  const currentName = $("#session-name").textContent || "";
  const name = window.prompt("Новое имя сессии:", currentName);
  if (name === null || !name.trim()) return;

  try {
    await api("/api/sessions/rename", {
      method: "POST",
      body: JSON.stringify({ name: name.trim() }),
    });
    await loadSessions();
    await loadHistory();
  } catch (error) {
    $("#status").textContent = error.message;
  }
});

$("#new-session").addEventListener("click", async () => {
  try {
    await api("/api/sessions", {
      method: "POST",
      body: JSON.stringify({}),
    });
    await loadSessions();
    await loadHistory();
  } catch (error) {
    $("#status").textContent = error.message;
  }
});

$("#logout").addEventListener("click", async () => {
  try {
    await api("/api/logout", { method: "POST", body: "{}" });
  } finally {
    csrfToken = "";
    showLogin();
  }
});

input.addEventListener("input", () => {
  input.style.height = "auto";
  input.style.height = `${Math.min(input.scrollHeight, 180)}px`;
});

input.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey) {
    event.preventDefault();
    $("#chat-form").requestSubmit();
  }
});

init();
