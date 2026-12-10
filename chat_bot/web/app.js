"use strict";

const $ = (selector) => document.querySelector(selector);
const loginView = $("#login-view");
const chatView = $("#chat-view");
const loginError = $("#login-error");
const messageList = $("#messages");
const scrollToBottomButton = $("#scroll-to-bottom");
const input = $("#message-input");

if (new URLSearchParams(location.search).has("layout-debug")) {
  const debugPanel = document.createElement("pre");
  debugPanel.className = "layout-debug-panel";
  debugPanel.setAttribute("aria-label", "Диагностика мобильной раскладки");
  document.body.append(debugPanel);

  const updateLayoutDebug = () => {
    const selectors = [
      ".mobile-topbar", ".mobile-topbar-actions", "#mobile-menu-toggle",
      "#mobile-new-session", "#mobile-search-toggle", "#chat-search",
      ".conversation-title",
    ];
    const lines = [`viewport: ${innerWidth} × ${innerHeight}`];
    for (const selector of selectors) {
      const element = document.querySelector(selector);
      if (!element) continue;
      const rect = element.getBoundingClientRect();
      const style = getComputedStyle(element);
      lines.push(
        `${selector}: ${Math.round(rect.x)},${Math.round(rect.y)} `
        + `${Math.round(rect.width)}×${Math.round(rect.height)} `
        + `display=${style.display} flex=${style.flex} `
        + `hidden=${element.classList.contains("hidden")}`,
      );
    }
    debugPanel.textContent = lines.join("\n");
  };
  window.addEventListener("resize", updateLayoutDebug);
  const observedElements = [
    ".mobile-topbar", ".mobile-topbar-actions", "#mobile-menu-toggle",
    "#mobile-new-session", "#mobile-search-toggle", "#chat-search",
    ".conversation-title",
  ].map((selector) => document.querySelector(selector)).filter(Boolean);
  const layoutObserver = new MutationObserver(updateLayoutDebug);
  for (const element of observedElements) {
    layoutObserver.observe(element, { attributes: true, attributeFilter: ["class", "style"] });
  }
  updateLayoutDebug();
}

function updateScrollToBottomButton() {
  const distance = messageList.scrollHeight - messageList.scrollTop
    - messageList.clientHeight;
  scrollToBottomButton.classList.toggle("hidden", distance <= 120);
}

messageList.addEventListener("scroll", updateScrollToBottomButton);
scrollToBottomButton.addEventListener("click", () => {
  messageList.scrollTo({ top: messageList.scrollHeight, behavior: "smooth" });
});
const sendButton = $("#send-button");
let csrfToken = "";
const historyCache = new Map();
const HISTORY_CACHE_TTL_MS = 30_000;
function invalidateHistory(sessionId) {
  if (sessionId) historyCache.delete(sessionId);
}
let webSearchEnabled = false;
const modelWebSearch = new Map();
const PRISM_LANGUAGES = new Map([
  ["python", "python"], ["py", "python"],
  ["bash", "bash"], ["sh", "bash"], ["shell", "bash"],
  ["javascript", "javascript"], ["js", "javascript"],
  ["json", "json"], ["webmanifest", "json"],
  ["sql", "sql"], ["yaml", "yaml"], ["yml", "yaml"],
  ["toml", "toml"], ["html", "markup"], ["xml", "markup"],
  ["svg", "markup"], ["css", "css"], ["diff", "diff"], ["patch", "diff"],
]);

const modelReasoningLevels = new Map();

function updateReasoningOptions(modelId, preferred = $("#reasoning-select").value) {
  const select = $("#reasoning-select");
  const levels = modelReasoningLevels.get(modelId) || [];
  const labels = {
    none: "none",
    low: "low",
    medium: "medium",
    high: "high",
    xhigh: "xhigh",
    max: "max",
  };
  select.replaceChildren();
  for (const level of levels) {
    const option = document.createElement("option");
    option.value = level;
    option.textContent = labels[level] || level;
    select.append(option);
  }
  select.disabled = levels.length === 0;
  if (levels.length) {
    select.value = levels.includes(preferred)
      ? preferred
      : (levels.includes("low") ? "low" : levels[0]);
  }
}

function updateWebSearchButton() {
  const button = $("#web-search-toggle");
  const supported = modelWebSearch.get($("#model-select").value) === true;
  button.disabled = !supported;
  button.setAttribute("aria-pressed", String(supported && webSearchEnabled));
  button.textContent = webSearchEnabled ? "◎ Поиск включён" : "◎ Умный поиск";
}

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

// Inline-разметка: `код`, [текст](https://...), **жирный**, *курсив*.
// Курсив только звёздочками: подчёркивания не трогаем (snake_case, __init__).
const INLINE_MARKDOWN =
  /`([^`\n]+)`|\[([^\]\n]+)\]\((https?:\/\/[^)\s]+)\)|\*\*(?!\s)(.+?)(?<!\s)\*\*|(?<![*\w])\*(?!\s|\*)([^*\n]+?)(?<!\s)\*(?![*\w])/g;

function appendInlineMarkdown(container, text) {
  let lastIndex = 0;
  for (const match of text.matchAll(INLINE_MARKDOWN)) {
    if (match.index > lastIndex) {
      container.append(document.createTextNode(text.slice(lastIndex, match.index)));
    }
    if (match[1] !== undefined) {
      const code = document.createElement("code");
      code.textContent = match[1];
      container.append(code);
    } else if (match[2] !== undefined) {
      const link = document.createElement("a");
      link.href = match[3];
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.textContent = match[2];
      container.append(link);
    } else if (match[4] !== undefined) {
      const strong = document.createElement("strong");
      appendInlineMarkdown(strong, match[4]);
      container.append(strong);
    } else if (match[5] !== undefined) {
      const em = document.createElement("em");
      appendInlineMarkdown(em, match[5]);
      container.append(em);
    }
    lastIndex = match.index + match[0].length;
  }
  if (lastIndex < text.length) {
    container.append(document.createTextNode(text.slice(lastIndex)));
  }
}

const MD_HEADING = /^\s{0,3}#{1,6}\s+(.*?)\s*#*\s*$/;
const MD_BULLET = /^\s{0,3}[-*+]\s+(.*)$/;
const MD_QUOTE = /^\s{0,3}>\s?(.*)$/;

// Блочная разметка: заголовки, списки, цитаты и абзацы. Строится только DOM.
function renderMarkdownText(container, text) {
  const lines = text.split("\n");
  let paragraph = null;
  let list = null;
  let quote = null;

  const closeBlocks = () => {
    paragraph = null;
    list = null;
    quote = null;
  };

  for (const line of lines) {
    const heading = line.match(MD_HEADING);
    const bullet = line.match(MD_BULLET);
    const quoteLine = line.match(MD_QUOTE);

    if (heading) {
      closeBlocks();
      const title = document.createElement("div");
      title.className = "md-heading";
      appendInlineMarkdown(title, heading[1]);
      container.append(title);
    } else if (bullet) {
      paragraph = null;
      quote = null;
      if (!list) {
        list = document.createElement("ul");
        list.className = "md-list";
        container.append(list);
      }
      const item = document.createElement("li");
      appendInlineMarkdown(item, bullet[1]);
      list.append(item);
    } else if (quoteLine) {
      paragraph = null;
      list = null;
      if (!quote) {
        quote = document.createElement("blockquote");
        quote.className = "md-quote";
        container.append(quote);
      } else {
        quote.append(document.createElement("br"));
      }
      appendInlineMarkdown(quote, quoteLine[1]);
    } else if (line.trim() === "") {
      closeBlocks();
    } else {
      list = null;
      quote = null;
      if (!paragraph) {
        paragraph = document.createElement("p");
        paragraph.className = "md-p";
        container.append(paragraph);
      } else {
        paragraph.append(document.createElement("br"));
      }
      appendInlineMarkdown(paragraph, line);
    }
  }
}

function renderAssistantText(container, text) {
  const codeFence = /```([^\n`]*)\r?\n([\s\S]*?)```/g;
  let lastIndex = 0;
  let match;

  while ((match = codeFence.exec(text)) !== null) {
    if (match.index > lastIndex) {
      renderMarkdownText(container, text.slice(lastIndex, match.index));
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
    const languageName = match[1].trim().toLowerCase().split(/\s+/, 1)[0];
    const prismLanguage = PRISM_LANGUAGES.get(languageName);
    if (prismLanguage) {
      code.classList.add(`language-${prismLanguage}`);
    }
    code.textContent = match[2];
    pre.append(code);
    toolbar.append(language, copy);
    panel.append(toolbar, pre);
    container.append(panel);
    if (prismLanguage && window.Prism) {
      window.Prism.highlightElement(code);
    }
    lastIndex = codeFence.lastIndex;
  }

  if (lastIndex < text.length) {
    renderMarkdownText(container, text.slice(lastIndex));
  }
}

function formatMessageTime(createdAt) {
  if (!createdAt) return "";
  const date = new Date(createdAt);
  if (Number.isNaN(date.getTime())) return "";
  return date.toLocaleString("ru-RU", {
    day: "2-digit",
    month: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function addMessage(role, text, createdAt = null) {
  const item = document.createElement("article");
  item.className = `message ${role}`;

  const label = document.createElement("div");
  label.className = "message-label";
  label.textContent = role === "user" ? "Вы" : "Ассистент";
  const timeText = formatMessageTime(createdAt);
  if (timeText) {
    const time = document.createElement("time");
    time.dateTime = new Date(createdAt).toISOString();
    time.className = "message-time";
    time.textContent = timeText;
    label.append(" · ", time);
  }

  const content = document.createElement("div");
  content.className = "message-content";
  if (role === "assistant") {
    renderAssistantText(content, text);
  } else {
    content.textContent = text;
  }

  const actions = document.createElement("div");
  actions.className = "message-actions";

  const copy = document.createElement("button");
  copy.type = "button";
  copy.className = "message-copy";
  copy.setAttribute("aria-label", "Копировать сообщение");
  copy.title = "Копировать сообщение";
  copy.textContent = "⧉";
  copy.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(text);
      copy.title = "Скопировано";
      copy.setAttribute("aria-label", "Сообщение скопировано");
      window.setTimeout(() => {
        copy.title = "Копировать сообщение";
        copy.setAttribute("aria-label", "Копировать сообщение");
      }, 1500);
    } catch {
      copy.title = "Не удалось скопировать";
      copy.setAttribute("aria-label", "Не удалось скопировать сообщение");
    }
  });

  actions.append(copy);
  item.append(label, content, actions);
  messageList.append(item);
  return item;
}

// Прокрутка ленты: ответ ассистента открываем с его начала, а не с низа.
function scrollMessageToTop(item) {
  const offset =
    item.getBoundingClientRect().top - messageList.getBoundingClientRect().top;
  messageList.scrollTop += offset - 8;
}

let chatSearchMatches = [];
let currentChatSearchMatch = -1;

function applyChatSearch() {
  messageList.querySelectorAll("mark.chat-search-hit").forEach((mark) => {
    mark.replaceWith(document.createTextNode(mark.textContent || ""));
  });
  messageList.normalize();

  const query = $("#chat-search-input").value.trim();
  if (!query) {
    chatSearchMatches = [];
    currentChatSearchMatch = -1;
    $("#chat-search-count").textContent = "0 / 0";
    return;
  }

  const walker = document.createTreeWalker(messageList, NodeFilter.SHOW_TEXT, {
    acceptNode(node) {
      return node.parentElement?.closest(".message-content")
        ? NodeFilter.FILTER_ACCEPT
        : NodeFilter.FILTER_REJECT;
    },
  });
  const textNodes = [];
  while (walker.nextNode()) textNodes.push(walker.currentNode);

  const needle = query.toLocaleLowerCase();
  for (const node of textNodes) {
    const text = node.nodeValue || "";
    const lower = text.toLocaleLowerCase();
    const ranges = [];
    let from = 0;
    while (true) {
      const index = lower.indexOf(needle, from);
      if (index < 0) break;
      ranges.push([index, index + query.length]);
      from = index + Math.max(query.length, 1);
    }

    for (const [start, end] of ranges.reverse()) {
      const after = node.splitText(end);
      const matched = node.splitText(start);
      const mark = document.createElement("mark");
      mark.className = "chat-search-hit";
      matched.parentNode.replaceChild(mark, matched);
      mark.append(matched);
      node.parentNode.insertBefore(mark, after);
    }
  }

  chatSearchMatches = Array.from(messageList.querySelectorAll("mark.chat-search-hit"));
  currentChatSearchMatch = chatSearchMatches.length ? 0 : -1;
  updateChatSearchSelection();
}

function updateChatSearchSelection() {
  chatSearchMatches.forEach((match, index) => {
    match.classList.toggle("current", index === currentChatSearchMatch);
  });
  const count = chatSearchMatches.length;
  $("#chat-search-count").textContent = count
    ? `${currentChatSearchMatch + 1} / ${count}`
    : "0 / 0";
  if (count) {
    chatSearchMatches[currentChatSearchMatch].scrollIntoView({
      behavior: "smooth",
      block: "center",
    });
  }
}

function moveChatSearch(direction) {
  if (!chatSearchMatches.length) return;
  currentChatSearchMatch =
    (currentChatSearchMatch + direction + chatSearchMatches.length) %
    chatSearchMatches.length;
  updateChatSearchSelection();
}

async function loadHistory(sessionId) {
  if (sessionId) {
    const cached = historyCache.get(sessionId);
    if (cached && Date.now() - cached.ts < HISTORY_CACHE_TTL_MS) {
      renderHistory(cached.data);
      return;
    }
  }
  const query = sessionId ? `?session_id=${encodeURIComponent(sessionId)}` : "";
  const data = await api(`/api/history${query}`);
  if (sessionId) historyCache.set(sessionId, { data, ts: Date.now() });
  renderHistory(data);
}

function renderHistory(data) {
  $("#session-name").textContent = data.session_name || "Основная";
  $("#model-name").textContent = data.model || "";
  $("#input-tokens").textContent = Number(data.total_input_tokens || 0).toLocaleString("ru-RU");
  $("#cached-tokens").textContent = Number(data.total_cache_read_tokens || 0).toLocaleString("ru-RU");
  $("#output-tokens").textContent = Number(data.total_output_tokens || 0).toLocaleString("ru-RU");
  $("#reasoning-tokens").textContent = Number(data.total_reasoning_tokens || 0).toLocaleString("ru-RU");
  $("#session-cost").textContent = `${Number(data.total_cost_rub || 0).toFixed(2)} ₽`;
  webSearchEnabled = Boolean(data.web_search);
  updateWebSearchButton();
  const contextTokens = Number(data.last_context_tokens || 0);
  const contextBudget = Number(data.context_budget || 0);
  $("#context-usage").textContent =
    `${contextTokens.toLocaleString("ru-RU")} / ${contextBudget.toLocaleString("ru-RU")}`;
  messageList.replaceChildren();
  if (data.summary) {
    $("#summary").textContent = `Краткая память предыдущей истории:\n${data.summary}`;
    $("#summary").classList.remove("hidden");
  } else {
    $("#summary").classList.add("hidden");
  }
  for (const message of data.messages || []) {
    addMessage(message.role, message.content, message.created_at);
  }
  messageList.scrollTop = messageList.scrollHeight;
}

async function loadModels(selectedModel) {
  const data = await api("/api/models");
  const select = $("#model-select");
  select.replaceChildren();
  modelWebSearch.clear();
  modelReasoningLevels.clear();

  for (const model of data.models || []) {
    const option = document.createElement("option");
    option.value = model.id;
    option.textContent = model.title;
    option.selected = model.id === selectedModel;
    modelWebSearch.set(model.id, Boolean(model.web_search));
    modelReasoningLevels.set(model.id, model.reasoning_levels || []);
    select.append(option);
  }
  updateReasoningOptions(selectedModel);
  updateWebSearchButton();
}

function updateActiveSession(sessionId) {
  document.querySelectorAll(".session-row").forEach((r) => {
    const isActive = r.dataset.sessionId === String(sessionId);
    r.classList.toggle("active", isActive);
    r.querySelector(".session-item")?.setAttribute("aria-selected", String(isActive));
  });
}

async function loadSessions() {
  const data = await api("/api/sessions");
  const list = $("#session-list");
  list.replaceChildren();

  for (const session of [...(data.sessions || [])].reverse()) {
    const row = document.createElement("div");
    row.className = `session-row${session.active ? " active" : ""}`;
    row.dataset.sessionId = session.id;

    const name = document.createElement("button");
    name.type = "button";
    name.className = "session-item";
    name.setAttribute("role", "option");
    name.setAttribute("aria-selected", String(Boolean(session.active)));
    name.textContent = session.name;

    const more = document.createElement("button");
    more.type = "button";
    more.className = "session-more";
    more.textContent = "⋯";
    more.setAttribute("aria-label", `Действия: ${session.name}`);
    more.setAttribute("aria-expanded", "false");

    const menu = document.createElement("div");
    menu.className = "session-menu hidden";
    menu.setAttribute("role", "menu");

    for (const [action, label] of [
      ["rename", "Переименовать"],
      ["download", "Скачать"],
      ["delete", "Удалить"],
    ]) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = `session-menu-action${action === "delete" ? " danger" : ""}`;
      button.dataset.action = action;
      button.setAttribute("role", "menuitem");
      button.textContent = label;
      menu.append(button);
    }

    row.append(name, more, menu);
    list.append(row);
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
    applyUploadConfig(config);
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
const conversation = $(".conversation");
const dropOverlay = $("#drop-overlay");

const WEB_MESSAGE_MAX_LENGTH = 8_192;
// Значения приходят из /api/config (SSOT: chat_bot/attachment_policy.py).
// Дефолты совпадают с сервером и нужны только до ответа конфига.
let WEB_UPLOAD_MAX_BYTES = 32_000_000;
let WEB_UPLOAD_MAX_FILES = 10;

function formatMegabytes(bytes) {
  return `${Math.round(bytes / 1_000_000)} МБ`;
}

function applyUploadConfig(config) {
  const limits = config.limits || {};
  if (limits.total_bytes) WEB_UPLOAD_MAX_BYTES = limits.total_bytes;
  if (limits.files) WEB_UPLOAD_MAX_FILES = limits.files;
  if (config.accept) fileInput.accept = config.accept;
}

function totalSizeError() {
  return `Общий размер файлов не должен превышать ${formatMegabytes(WEB_UPLOAD_MAX_BYTES)}.`;
}

$("#attach-button").addEventListener("click", () => fileInput.click());

function setSelectedFiles(files) {
  const transfer = new DataTransfer();
  for (const file of files) transfer.items.add(file);
  fileInput.files = transfer.files;

  selectedFile.replaceChildren();
  if (files.length) {
    const label = document.createElement("span");
    label.textContent = `Прикреплено файлов: ${files.length}`;
    selectedFile.append(label);

    const list = document.createElement("div");
    list.className = "selected-file-list";
    files.forEach((file, index) => {
      const item = document.createElement("div");
      item.className = "selected-file-item";

      const name = document.createElement("span");
      name.className = "selected-file-name";
      name.textContent = file.name;

      const remove = document.createElement("button");
      remove.className = "selected-file-remove";
      remove.type = "button";
      remove.textContent = "×";
      remove.setAttribute("aria-label", `Удалить файл ${file.name}`);
      remove.addEventListener("click", () => {
        const currentFiles = Array.from(fileInput.files || []);
        currentFiles.splice(index, 1);
        setSelectedFiles(currentFiles);
      });

      item.append(name, remove);
      list.append(item);
    });
    selectedFile.append(list);
  }
  selectedFile.classList.toggle("hidden", !files.length);
}

fileInput.addEventListener("change", () => {
  setSelectedFiles(Array.from(fileInput.files || []));
});

let dragDepth = 0;

function hasDraggedFiles(event) {
  return Array.from(event.dataTransfer?.types || []).includes("Files");
}

conversation.addEventListener("dragenter", (event) => {
  if (!hasDraggedFiles(event)) return;
  event.preventDefault();
  dragDepth += 1;
  dropOverlay.classList.remove("hidden");
});

conversation.addEventListener("dragover", (event) => {
  if (!hasDraggedFiles(event)) return;
  event.preventDefault();
  event.dataTransfer.dropEffect = "copy";
});

conversation.addEventListener("dragleave", (event) => {
  if (!hasDraggedFiles(event)) return;
  event.preventDefault();
  dragDepth = Math.max(0, dragDepth - 1);
  if (!dragDepth) dropOverlay.classList.add("hidden");
});

conversation.addEventListener("drop", (event) => {
  if (!hasDraggedFiles(event)) return;
  event.preventDefault();
  dragDepth = 0;
  dropOverlay.classList.add("hidden");

  const droppedFiles = Array.from(event.dataTransfer.files || []);
  const files = [...Array.from(fileInput.files || []), ...droppedFiles];
  if (files.length > WEB_UPLOAD_MAX_FILES) {
    $("#status").textContent = `Можно отправить не более ${WEB_UPLOAD_MAX_FILES} файлов за раз.`;
    return;
  }
  if (files.reduce((total, file) => total + file.size, 0) > WEB_UPLOAD_MAX_BYTES) {
    $("#status").textContent = totalSizeError();
    return;
  }

  setSelectedFiles(files);
  $("#status").textContent = "";
});

$("#chat-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const text = input.value.trim();
  let files = Array.from(fileInput.files || []);
  if ((!text && !files.length) || sendButton.disabled) return;

  let messageText = text;
  if (text.length > WEB_MESSAGE_MAX_LENGTH) {
    files.push(new File(
      [text],
      "длинное-сообщение.txt",
      { type: "text/plain;charset=utf-8" },
    ));
    messageText = "Выполни запрос, содержащийся в приложенном текстовом файле.";
  }

  if (files.length > WEB_UPLOAD_MAX_FILES) {
    $("#status").textContent = `Можно отправить не более ${WEB_UPLOAD_MAX_FILES} файлов за раз.`;
    return;
  }
  if (files.reduce((total, file) => total + file.size, 0) > WEB_UPLOAD_MAX_BYTES) {
    $("#status").textContent = totalSizeError();
    return;
  }

  const attachmentLabel = files.map((file) => `📎 ${file.name}`).join("\n");
  addMessage(
    "user",
    [messageText, attachmentLabel].filter(Boolean).join("\n"),
    new Date().toISOString(),
  );
  messageList.scrollTop = messageList.scrollHeight;
  input.value = "";
  resizeComposerInput();
  sendButton.disabled = true;
  const reasoningEffort = $("#reasoning-select").value || "low";
  $("#status").textContent = "Модель готовит ответ…";

  try {
    let result;
    if (files.length) {
      const form = new FormData();
      for (const file of files) form.append("files", file);
      form.append("message_text", messageText);
      form.append("reasoning_effort", reasoningEffort);
      result = await api("/api/chat/upload", { method: "POST", body: form });
      setSelectedFiles([]);
    } else {
      result = await api("/api/chat", {
        method: "POST",
        body: JSON.stringify({ message: messageText, reasoning_effort: reasoningEffort }),
      });
    }

    const answerItem = addMessage(
      "assistant",
      result.text,
      new Date().toISOString(),
    );
    scrollMessageToTop(answerItem);
    const history = await api("/api/history");
    $("#input-tokens").textContent = Number(history.total_input_tokens || 0).toLocaleString("ru-RU");
    $("#cached-tokens").textContent = Number(history.total_cache_read_tokens || 0).toLocaleString("ru-RU");
    $("#output-tokens").textContent = Number(history.total_output_tokens || 0).toLocaleString("ru-RU");
    $("#session-cost").textContent = `${Number(history.total_cost_rub || 0).toFixed(2)} ₽`;
    const contextTokens = Number(history.last_context_tokens || 0);
    const contextBudget = Number(history.context_budget || 0);
    $("#context-usage").textContent =
      `${contextTokens.toLocaleString("ru-RU")} / ${contextBudget.toLocaleString("ru-RU")}`;
    await loadBalance();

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

const sessionsToggle = $("#sessions-toggle");

function updateSessionsToggle() {
  const sidebar = $("#sessions-sidebar");
  const expanded = sidebar.classList.contains("open");

  sessionsToggle.setAttribute("aria-expanded", String(expanded));
  sessionsToggle.setAttribute(
    "aria-label",
    expanded ? "Свернуть боковое меню" : "Открыть боковое меню",
  );
  sessionsToggle.textContent = expanded ? "×" : "☰";
}

function clearSearchModes() {
  const conversation = document.querySelector(".conversation");
  conversation.classList.remove("search-topbar", "search-sidebar");
  document.querySelector(".mobile-topbar").classList.remove("search-open");
  document.querySelector(".mobile-topbar-actions").classList.remove("search-open");
  document.querySelector(".sidebar-top-actions").classList.remove("search-open");
}

function openSearch(host) {
  const panel = $("#chat-search");
  const conversation = document.querySelector(".conversation");
  clearSearchModes();
  conversation.classList.add(host);
  if (host === "search-topbar") {
    document.querySelector(".mobile-topbar-actions").classList.add("search-open");
    document.querySelector(".mobile-topbar").classList.add("search-open");
  } else {
    document.querySelector(".sidebar-top-actions").classList.add("search-open");
  }
  panel.classList.remove("hidden");
  $("#chat-search-input").focus();
}

function closeInlineSearch() {
  clearSearchModes();
  $("#chat-search").classList.add("hidden");
}

function closeSidebar() {
  const sidebar = $("#sessions-sidebar");
  if (!sidebar.classList.contains("open")) return;

  sidebar.classList.remove("open");
  document.querySelector(".conversation").classList.remove("search-sidebar");
  document.querySelector(".sidebar-top-actions").classList.remove("search-open");
  $("#sidebar-overlay").classList.add("hidden");
  updateSessionsToggle();
}

$("#mobile-menu-toggle").addEventListener("click", () => {
  const sidebar = $("#sessions-sidebar");
  sidebar.classList.add("open");
  $("#sidebar-overlay").classList.remove("hidden");
  updateSessionsToggle();
});

$("#mobile-search-toggle").addEventListener("click", () => {
  const actions = document.querySelector(".mobile-topbar-actions");
  if (actions.classList.contains("search-open")) return;
  openSearch("search-topbar");
});

$("#chat-search-toggle").addEventListener("click", () => {
  const actions = document.querySelector(".sidebar-top-actions");
  if (actions.classList.contains("search-open")) return;
  openSearch("search-sidebar");
});

$("#chat-search-close").addEventListener("click", closeInlineSearch);

$("#mobile-new-session").addEventListener("click", () => {
  $("#new-session").click();
});

sessionsToggle.addEventListener("click", () => {
  const sidebar = $("#sessions-sidebar");

  if (sidebar.classList.contains("open")) {
    closeSidebar();
  } else {
    sidebar.classList.add("open");
    $("#sidebar-overlay").classList.remove("hidden");
    updateSessionsToggle();
  }
});

$("#sidebar-overlay").addEventListener("click", closeSidebar);

updateSessionsToggle();

$("#model-select").addEventListener("change", async (event) => {
  try {
    const result = await api("/api/model", {
      method: "POST",
      body: JSON.stringify({ model_id: event.target.value }),
    });
    $("#model-name").textContent = result.id;
    updateReasoningOptions(result.id);
    await loadHistory();
    updateWebSearchButton();
  } catch (error) {
    $("#status").textContent = error.message;
    await loadHistory();
    await loadModels($("#model-name").textContent);
  }
});

$("#web-search-toggle").addEventListener("click", async () => {
  const button = $("#web-search-toggle");
  button.disabled = true;
  try {
    const result = await api("/api/web-search", {
      method: "POST",
      body: JSON.stringify({ enabled: !webSearchEnabled }),
    });
    webSearchEnabled = Boolean(result.enabled);
  } catch (error) {
    $("#status").textContent = error.message;
  } finally {
    updateWebSearchButton();
  }
});

$("#session-list").addEventListener("click", async (event) => {
  const row = event.target.closest(".session-row");
  if (!row) return;

  const more = event.target.closest(".session-more");
  if (more) {
    const menu = row.querySelector(".session-menu");
    const opening = menu.classList.contains("hidden");
    document.querySelectorAll(".session-menu").forEach((item) => item.classList.add("hidden"));
    document.querySelectorAll(".session-more").forEach((item) => item.setAttribute("aria-expanded", "false"));
    menu.classList.toggle("hidden", !opening);
    more.setAttribute("aria-expanded", String(opening));
    return;
  }

  const action = event.target.closest(".session-menu-action");
  if (action) {
    const sessionId = row.dataset.sessionId;
    const sessionName = row.querySelector(".session-item").textContent;
    const wasActive = row.classList.contains("active");
    row.querySelector(".session-menu").classList.add("hidden");
    row.querySelector(".session-more").setAttribute("aria-expanded", "false");

    try {
      if (action.dataset.action === "rename") {
        const name = window.prompt("Новое имя сессии:", sessionName);
        if (name === null || !name.trim()) return;
        await api("/api/sessions/rename", {
          method: "POST",
          body: JSON.stringify({ session_id: sessionId, name: name.trim() }),
        });
        await loadSessions();
        invalidateHistory(sessionId);
        if (wasActive) await loadHistory();
      } else if (action.dataset.action === "delete") {
        if (!window.confirm(`Удалить сессию «${sessionName}»? Это действие нельзя отменить.`)) return;
        await api("/api/sessions/delete", {
          method: "POST",
          body: JSON.stringify({ session_id: sessionId }),
        });
        await loadSessions();
        invalidateHistory(sessionId);
        await loadHistory();
      } else if (action.dataset.action === "download") {
        const response = await fetch(
          `/api/sessions/${encodeURIComponent(sessionId)}/export`,
          { credentials: "same-origin" },
        );
        if (!response.ok) {
          const body = await response.json().catch(() => ({}));
          throw new Error(body.detail || "Не удалось скачать сессию");
        }
        const blob = await response.blob();
        const url = URL.createObjectURL(blob);
        const link = document.createElement("a");
        link.href = url;
        link.download = `${sessionName.replace(/[\\/:*?"<>|]/g, "_")}.md`;
        link.click();
        window.setTimeout(() => URL.revokeObjectURL(url), 1000);
      }
    } catch (error) {
      $("#status").textContent = error.message;
    }
    return;
  }

  if (event.target.closest(".session-item")) {
    const sessionId = row.dataset.sessionId;
    updateActiveSession(sessionId);
    closeSidebar();
    try {
      await Promise.all([
        api("/api/sessions/select", {
          method: "POST",
          body: JSON.stringify({ session_id: sessionId }),
        }),
        loadHistory(sessionId),
      ]);
    } catch (error) {
      $("#status").textContent = error.message;
      await loadSessions();
    }
  }
});

document.addEventListener("click", (event) => {
  if (event.target.closest(".session-row")) return;
  document.querySelectorAll(".session-menu").forEach((menu) => menu.classList.add("hidden"));
  document.querySelectorAll(".session-more").forEach((button) => button.setAttribute("aria-expanded", "false"));
});

document.addEventListener("keydown", (event) => {
  if (event.key !== "Escape") return;
  closeSidebar();
  document.querySelectorAll(".session-menu").forEach((menu) => menu.classList.add("hidden"));
  document.querySelectorAll(".session-more").forEach((button) => button.setAttribute("aria-expanded", "false"));
});

$("#chat-search-close").addEventListener("click", () => {
  $("#chat-search-input").value = "";
  applyChatSearch();
});

$("#chat-search-input").addEventListener("input", applyChatSearch);
$("#chat-search-prev").addEventListener("click", () => moveChatSearch(-1));
$("#chat-search-next").addEventListener("click", () => moveChatSearch(1));
$("#chat-search-input").addEventListener("keydown", (event) => {
  if (event.key === "Enter") {
    event.preventDefault();
    moveChatSearch(event.shiftKey ? -1 : 1);
  } else if (event.key === "Escape") {
    $("#chat-search-close").click();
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

function resizeComposerInput() {
  const maxHeight = 240;
  input.style.height = "0px";
  const contentHeight = input.scrollHeight;
  input.style.height = `${Math.max(54, Math.min(contentHeight, maxHeight))}px`;
  input.style.overflowY = contentHeight > maxHeight ? "auto" : "hidden";
}

input.addEventListener("input", resizeComposerInput);
resizeComposerInput();

input.addEventListener("keydown", (event) => {
  if (event.key !== "Enter" || event.shiftKey) return;

  // На телефонах Enter добавляет новую строку; отправка — кнопкой со стрелкой.
  if (window.matchMedia("(pointer: coarse)").matches) return;

  event.preventDefault();
  $("#chat-form").requestSubmit();
});

init();
