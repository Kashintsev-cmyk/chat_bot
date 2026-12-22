"use strict";

const $ = (selector) => document.querySelector(selector);

// --- Элементы, которые используются в нескольких местах -------------------
const loginView = $("#login-view");
const chatView = $("#chat-view");
const loginError = $("#login-error");
const messageList = $("#messages");
const scrollToBottomButton = $("#scroll-to-bottom");
const input = $("#message-input");
const sendButton = $("#send-button");
const statusEl = $("#status");
const summaryEl = $("#summary");
const sidebar = $("#sessions-sidebar");
const sidebarOverlay = $("#sidebar-overlay");
const sessionList = $("#session-list");
const modelSelect = $("#model-select");
const reasoningSelect = $("#reasoning-select");
const webSearchButton = $("#web-search-toggle");
const topbar = $(".topbar");
const chatSearch = $("#chat-search");
const chatSearchInput = $("#chat-search-input");
const chatSearchCount = $("#chat-search-count");
const conversation = $(".conversation");
const fileInput = $("#file-input");
const selectedFile = $("#selected-file");
const dropOverlay = $("#drop-overlay");

// Диагностику раскладки грузим отдельным файлом и только по запросу.
if (new URLSearchParams(location.search).has("layout-debug")) {
  const script = document.createElement("script");
  script.src = "/layout-debug.js?v=opt-v3";
  document.head.append(script);
}

// --- Состояние ------------------------------------------------------------
let csrfToken = "";
let signedIn = false;
let currentModel = "";
let webSearchEnabled = false;
// id модели -> { webSearch, reasoningLevels }
const models = new Map();
const historyCache = new Map();
const HISTORY_CACHE_TTL_MS = 30_000;

const PRISM_LANGUAGES = new Map([
  ["python", "python"], ["py", "python"],
  ["bash", "bash"], ["sh", "bash"], ["shell", "bash"],
  ["javascript", "javascript"], ["js", "javascript"],
  ["json", "json"], ["webmanifest", "json"],
  ["sql", "sql"], ["yaml", "yaml"], ["yml", "yaml"],
  ["toml", "toml"], ["html", "markup"], ["xml", "markup"],
  ["svg", "markup"], ["css", "css"], ["diff", "diff"], ["patch", "diff"],
]);

// --- Утилиты --------------------------------------------------------------
const formatNumber = (value) => Number(value || 0).toLocaleString("ru-RU");
const formatRub = (value) => `${Number(value || 0).toFixed(2)} ₽`;
const setStatus = (text) => { statusEl.textContent = text; };
const setText = (selector, text) => { $(selector).textContent = text; };
// Плавная прокрутка, если пользователь не просил «меньше анимации».
const scrollBehavior = () => (
  window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth"
);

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
  if (response.status === 401 && signedIn) {
    // Вход истёк посреди работы: возвращаем на экран входа.
    showLogin("Сессия истекла. Войдите снова.");
  }
  if (!response.ok) throw new Error(body.detail || "Ошибка запроса");
  return body;
}

const post = (path, data = {}) => api(path, { method: "POST", body: JSON.stringify(data) });

// Копирование в буфер. onState получает "done", затем "idle" или "fail".
async function copyText(text, onState) {
  try {
    await navigator.clipboard.writeText(text);
    onState("done");
    window.setTimeout(() => onState("idle"), 1500);
  } catch {
    onState("fail");
  }
}

// --- Модели, рассуждение, веб-поиск --------------------------------------
function updateReasoningOptions(modelId, preferred = reasoningSelect.value) {
  const levels = models.get(modelId)?.reasoningLevels || [];
  reasoningSelect.replaceChildren();
  for (const level of levels) {
    const option = document.createElement("option");
    option.value = level;
    option.textContent = level;
    reasoningSelect.append(option);
  }
  reasoningSelect.disabled = levels.length === 0;
  if (levels.length) {
    reasoningSelect.value = levels.includes(preferred)
      ? preferred
      : (levels.includes("low") ? "low" : levels[0]);
  }
}

function updateWebSearchButton() {
  const supported = models.get(modelSelect.value)?.webSearch === true;
  webSearchButton.disabled = !supported;
  webSearchButton.setAttribute("aria-pressed", String(supported && webSearchEnabled));
  webSearchButton.textContent = webSearchEnabled ? "◎ Поиск включён" : "◎ Умный поиск";
}

async function loadModels(selectedModel) {
  const data = await api("/api/models");
  modelSelect.replaceChildren();
  models.clear();

  for (const model of data.models || []) {
    const option = document.createElement("option");
    option.value = model.id;
    option.textContent = model.title;
    option.selected = model.id === selectedModel;
    models.set(model.id, {
      webSearch: Boolean(model.web_search),
      reasoningLevels: model.reasoning_levels || [],
    });
    modelSelect.append(option);
  }
  updateReasoningOptions(selectedModel);
  updateWebSearchButton();
}

// --- Вход / выход ---------------------------------------------------------
function showLogin(error = "") {
  signedIn = false;
  chatView.classList.add("hidden");
  loginView.classList.remove("hidden");
  if (error) {
    loginError.textContent = error;
    loginError.classList.remove("hidden");
  }
}

// --- Markdown -------------------------------------------------------------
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
const MD_ORDERED = /^\s{0,3}(\d{1,9})[.)]\s+(.*)$/;
const MD_QUOTE = /^\s{0,3}>\s?(.*)$/;
const MD_TABLE_SEPARATOR = /^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$/;

function splitTableRow(line) {
  let row = line.trim();
  if (row.startsWith("|")) row = row.slice(1);
  if (row.endsWith("|")) row = row.slice(0, -1);
  return row.split("|").map((cell) => cell.trim());
}

function tableAlignment(cell) {
  const starts = cell.startsWith(":");
  const ends = cell.endsWith(":");
  if (starts && ends) return "center";
  if (ends) return "right";
  if (starts) return "left";
  return "";
}

function renderMarkdownTable(container, header, alignments, rows) {
  const wrap = document.createElement("div");
  wrap.className = "md-table-wrap";
  const table = document.createElement("table");
  table.className = "md-table";

  const headRow = table.createTHead().insertRow();
  header.forEach((text, index) => {
    const th = document.createElement("th");
    th.scope = "col";
    if (alignments[index]) th.style.textAlign = alignments[index];
    appendInlineMarkdown(th, text);
    headRow.append(th);
  });

  const body = table.createTBody();
  for (const cells of rows) {
    const tr = body.insertRow();
    header.forEach((_, index) => {
      const td = tr.insertCell();
      if (alignments[index]) td.style.textAlign = alignments[index];
      appendInlineMarkdown(td, cells[index] ?? "");
    });
  }

  wrap.append(table);
  container.append(wrap);
}

// Блочная разметка: заголовки, списки, цитаты, таблицы и абзацы. Строится только DOM.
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

  for (let index = 0; index < lines.length; index += 1) {
    const line = lines[index];
    const nextLine = lines[index + 1];

    // Таблица: строка заголовка с «|» и сразу за ней строка-разделитель ---.
    if (
      line.includes("|") && nextLine !== undefined
      && nextLine.includes("|") && MD_TABLE_SEPARATOR.test(nextLine)
    ) {
      closeBlocks();
      const header = splitTableRow(line);
      const alignments = splitTableRow(nextLine).map(tableAlignment);
      const rows = [];
      index += 2;
      while (index < lines.length && lines[index].trim() !== "" && lines[index].includes("|")) {
        rows.push(splitTableRow(lines[index]));
        index += 1;
      }
      index -= 1;
      renderMarkdownTable(container, header, alignments, rows);
      continue;
    }

    const heading = line.match(MD_HEADING);
    const bullet = line.match(MD_BULLET);
    const ordered = line.match(MD_ORDERED);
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
      if (!list || list.tagName !== "UL") {
        list = document.createElement("ul");
        list.className = "md-list";
        container.append(list);
      }
      const item = document.createElement("li");
      appendInlineMarkdown(item, bullet[1]);
      list.append(item);
    } else if (ordered) {
      paragraph = null;
      quote = null;
      if (!list || list.tagName !== "OL") {
        list = document.createElement("ol");
        list.className = "md-list";
        list.start = Number(ordered[1]);
        container.append(list);
      }
      const item = document.createElement("li");
      appendInlineMarkdown(item, ordered[2]);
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

const CODE_COPY_LABELS = {
  idle: "Копировать",
  done: "Скопировано",
  fail: "Не удалось скопировать",
};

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

    const codeText = match[2];
    const copy = document.createElement("button");
    copy.type = "button";
    copy.className = "copy-code";
    copy.textContent = CODE_COPY_LABELS.idle;
    copy.addEventListener("click", () => copyText(codeText, (state) => {
      copy.textContent = CODE_COPY_LABELS[state];
    }));

    const pre = document.createElement("pre");
    const code = document.createElement("code");
    const languageName = match[1].trim().toLowerCase().split(/\s+/, 1)[0];
    const prismLanguage = PRISM_LANGUAGES.get(languageName);
    if (prismLanguage) {
      code.classList.add(`language-${prismLanguage}`);
    }
    code.textContent = codeText;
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

// --- Сообщения ------------------------------------------------------------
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

// [title, aria-label] кнопки копирования сообщения в каждом состоянии.
const MESSAGE_COPY_LABELS = {
  idle: ["Копировать сообщение", "Копировать сообщение"],
  done: ["Скопировано", "Сообщение скопировано"],
  fail: ["Не удалось скопировать", "Не удалось скопировать сообщение"],
};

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
  copy.textContent = "⧉";
  const setCopyState = (state) => {
    const [title, ariaLabel] = MESSAGE_COPY_LABELS[state];
    copy.title = title;
    copy.setAttribute("aria-label", ariaLabel);
  };
  setCopyState("idle");
  copy.addEventListener("click", () => copyText(text, setCopyState));

  actions.append(copy);
  item.append(label, content, actions);
  messageList.append(item);
  return item;
}

// Источники веб-поиска: ссылки внутри сообщения ассистента.
function appendSources(item, sources) {
  const box = document.createElement("div");
  box.className = "message-sources";
  for (const source of sources || []) {
    if (!/^https?:\/\//i.test(source.url || "")) continue;
    const link = document.createElement("a");
    link.href = source.url;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    link.textContent = source.title || source.url;
    box.append(link);
  }
  if (box.childElementCount) item.append(box);
}

// Прокрутка ленты: ответ ассистента открываем с его начала, а не с низа.
function scrollMessageToTop(item) {
  const offset =
    item.getBoundingClientRect().top - messageList.getBoundingClientRect().top;
  messageList.scrollTop += offset - 8;
}

function updateScrollToBottomButton() {
  const distance = messageList.scrollHeight - messageList.scrollTop
    - messageList.clientHeight;
  scrollToBottomButton.classList.toggle("hidden", distance <= 120);
}

messageList.addEventListener("scroll", updateScrollToBottomButton);
scrollToBottomButton.addEventListener("click", () => {
  messageList.scrollTo({ top: messageList.scrollHeight, behavior: scrollBehavior() });
});

// --- Поиск по чату --------------------------------------------------------
let chatSearchMatches = [];
let currentChatSearchMatch = -1;

function applyChatSearch() {
  messageList.querySelectorAll("mark.chat-search-hit").forEach((mark) => {
    mark.replaceWith(document.createTextNode(mark.textContent || ""));
  });
  messageList.normalize();

  const query = chatSearchInput.value.trim();
  if (!query) {
    chatSearchMatches = [];
    currentChatSearchMatch = -1;
    chatSearchCount.textContent = "0 / 0";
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
  chatSearchCount.textContent = count
    ? `${currentChatSearchMatch + 1} / ${count}`
    : "0 / 0";
  if (count) {
    chatSearchMatches[currentChatSearchMatch].scrollIntoView({
      behavior: scrollBehavior(),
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

function openSearch() {
  topbar.classList.add("search-open");
  chatSearch.classList.remove("hidden");
  chatSearchInput.focus();
}

function closeSearch() {
  topbar.classList.remove("search-open");
  chatSearch.classList.add("hidden");
  chatSearchInput.value = "";
  applyChatSearch();
}

$("#search-toggle").addEventListener("click", openSearch);
$("#chat-search-close").addEventListener("click", closeSearch);
chatSearchInput.addEventListener("input", applyChatSearch);
$("#chat-search-prev").addEventListener("click", () => moveChatSearch(-1));
$("#chat-search-next").addEventListener("click", () => moveChatSearch(1));
chatSearchInput.addEventListener("keydown", (event) => {
  if (event.key === "Enter") {
    event.preventDefault();
    moveChatSearch(event.shiftKey ? -1 : 1);
  } else if (event.key === "Escape") {
    closeSearch();
  }
});

// --- История и статистика -------------------------------------------------
// Блок статистики сессии: один раз в renderHistory и после каждого ответа.
function renderStats(data) {
  setText("#input-tokens", formatNumber(data.total_input_tokens));
  setText("#cached-tokens", formatNumber(data.total_cache_read_tokens));
  setText("#output-tokens", formatNumber(data.total_output_tokens));
  setText("#reasoning-tokens", formatNumber(data.total_reasoning_tokens));
  setText("#session-cost", formatRub(data.total_cost_rub));
  setText(
    "#context-usage",
    `${formatNumber(data.last_context_tokens)} / ${formatNumber(data.context_budget)}`,
  );
}

function renderHistory(data) {
  setText("#session-name", data.session_name || "Основная");
  currentModel = data.model || "";
  renderStats(data);
  webSearchEnabled = Boolean(data.web_search);
  updateWebSearchButton();
  messageList.replaceChildren();
  if (data.summary) {
    summaryEl.textContent = `Краткая память предыдущей истории:\n${data.summary}`;
    summaryEl.classList.remove("hidden");
  } else {
    summaryEl.classList.add("hidden");
  }
  for (const message of data.messages || []) {
    addMessage(message.role, message.content, message.created_at);
  }
  messageList.scrollTop = messageList.scrollHeight;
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

// --- Сессии ---------------------------------------------------------------
function setRowActive(row, isActive) {
  row.classList.toggle("active", isActive);
  const item = row.querySelector(".session-item");
  if (isActive) item.setAttribute("aria-current", "true");
  else item.removeAttribute("aria-current");
}

function updateActiveSession(sessionId) {
  document.querySelectorAll(".session-row").forEach((row) => {
    setRowActive(row, row.dataset.sessionId === String(sessionId));
  });
}

function closeSessionMenus() {
  document.querySelectorAll(".session-menu").forEach((menu) => menu.classList.add("hidden"));
  document.querySelectorAll(".session-more").forEach((button) => button.setAttribute("aria-expanded", "false"));
}

const SESSION_MENU_ACTIONS = [
  ["rename", "Переименовать"],
  ["download", "Скачать"],
  ["delete", "Удалить"],
];

async function loadSessions() {
  const data = await api("/api/sessions");
  sessionList.replaceChildren();

  for (const session of [...(data.sessions || [])].reverse()) {
    const row = document.createElement("div");
    row.className = "session-row";
    row.dataset.sessionId = session.id;

    const name = document.createElement("button");
    name.type = "button";
    name.className = "session-item";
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

    for (const [action, label] of SESSION_MENU_ACTIONS) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = `session-menu-action${action === "delete" ? " danger" : ""}`;
      button.dataset.action = action;
      button.setAttribute("role", "menuitem");
      button.textContent = label;
      menu.append(button);
    }

    row.append(name, more, menu);
    sessionList.append(row);
    setRowActive(row, Boolean(session.active));
  }
}

async function createSession() {
  try {
    await post("/api/sessions");
    await loadSessions();
    await loadHistory();
  } catch (error) {
    setStatus(error.message);
  }
}

async function downloadSession(sessionId, sessionName) {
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

sessionList.addEventListener("click", async (event) => {
  const row = event.target.closest(".session-row");
  if (!row) return;

  const more = event.target.closest(".session-more");
  if (more) {
    const menu = row.querySelector(".session-menu");
    const opening = menu.classList.contains("hidden");
    closeSessionMenus();
    menu.classList.toggle("hidden", !opening);
    more.setAttribute("aria-expanded", String(opening));
    return;
  }

  const action = event.target.closest(".session-menu-action");
  if (action) {
    const sessionId = row.dataset.sessionId;
    const sessionName = row.querySelector(".session-item").textContent;
    const wasActive = row.classList.contains("active");
    closeSessionMenus();

    try {
      if (action.dataset.action === "rename") {
        const name = window.prompt("Новое имя сессии:", sessionName);
        if (name === null || !name.trim()) return;
        await post("/api/sessions/rename", { session_id: sessionId, name: name.trim() });
        historyCache.clear();
        await loadSessions();
        if (wasActive) await loadHistory();
      } else if (action.dataset.action === "delete") {
        if (!window.confirm(`Удалить сессию «${sessionName}»? Это действие нельзя отменить.`)) return;
        await post("/api/sessions/delete", { session_id: sessionId });
        historyCache.clear();
        await loadSessions();
        await loadHistory();
      } else if (action.dataset.action === "download") {
        await downloadSession(sessionId, sessionName);
      }
    } catch (error) {
      setStatus(error.message);
    }
    return;
  }

  if (event.target.closest(".session-item")) {
    const sessionId = row.dataset.sessionId;
    updateActiveSession(sessionId);
    closeSidebar();
    try {
      await Promise.all([
        post("/api/sessions/select", { session_id: sessionId }),
        loadHistory(sessionId),
      ]);
    } catch (error) {
      setStatus(error.message);
      await loadSessions();
    }
  }
});

document.addEventListener("click", (event) => {
  if (!event.target.closest(".session-row")) closeSessionMenus();
});

$("#new-session").addEventListener("click", createSession);
$("#topbar-new-session").addEventListener("click", createSession);

// --- Сайдбар --------------------------------------------------------------
function closeSidebar() {
  if (!sidebar.classList.contains("open")) return;
  sidebar.classList.remove("open");
  sidebarOverlay.classList.add("hidden");
}

$("#menu-toggle").addEventListener("click", () => {
  sidebar.classList.add("open");
  sidebarOverlay.classList.remove("hidden");
});
sidebarOverlay.addEventListener("click", closeSidebar);

document.addEventListener("keydown", (event) => {
  if (event.key !== "Escape") return;
  closeSidebar();
  closeSessionMenus();
});

modelSelect.addEventListener("change", async (event) => {
  try {
    const result = await post("/api/model", { model_id: event.target.value });
    currentModel = result.id;
    updateReasoningOptions(result.id);
    await loadHistory();
    updateWebSearchButton();
  } catch (error) {
    setStatus(error.message);
    await loadHistory();
    await loadModels(currentModel);
  }
});

webSearchButton.addEventListener("click", async () => {
  webSearchButton.disabled = true;
  try {
    const result = await post("/api/web-search", { enabled: !webSearchEnabled });
    webSearchEnabled = Boolean(result.enabled);
  } catch (error) {
    setStatus(error.message);
  } finally {
    updateWebSearchButton();
  }
});

$("#logout").addEventListener("click", async () => {
  try {
    await post("/api/logout");
  } finally {
    csrfToken = "";
    showLogin();
  }
});

// --- Вложения -------------------------------------------------------------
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

function filesError(files) {
  if (files.length > WEB_UPLOAD_MAX_FILES) {
    return `Можно отправить не более ${WEB_UPLOAD_MAX_FILES} файлов за раз.`;
  }
  if (files.reduce((total, file) => total + file.size, 0) > WEB_UPLOAD_MAX_BYTES) {
    return `Общий размер файлов не должен превышать ${formatMegabytes(WEB_UPLOAD_MAX_BYTES)}.`;
  }
  return "";
}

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

$("#attach-button").addEventListener("click", () => fileInput.click());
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
  const error = filesError(files);
  if (error) {
    setStatus(error);
    return;
  }

  setSelectedFiles(files);
  setStatus("");
});

// --- Поле ввода и отправка ------------------------------------------------
// Границы высоты берём из CSS (min-height / max-height у textarea).
function resizeComposerInput() {
  const style = getComputedStyle(input);
  const minHeight = parseFloat(style.minHeight) || 54;
  const maxHeight = parseFloat(style.maxHeight) || 240;
  input.style.height = "0px";
  const contentHeight = input.scrollHeight;
  input.style.height = `${Math.max(minHeight, Math.min(contentHeight, maxHeight))}px`;
  input.style.overflowY = contentHeight > maxHeight ? "auto" : "hidden";
}

input.addEventListener("input", resizeComposerInput);
window.addEventListener("resize", resizeComposerInput);

// Mobile keyboard viewport fix.
if (
  window.visualViewport &&
  window.matchMedia("(pointer: coarse)").matches
) {
  const vv = window.visualViewport;
  const root = document.documentElement;
  let frame = 0;
  let settleTimer = 0;

  function updateKeyboardViewport() {
    frame = 0;

    if (Math.abs(vv.scale - 1) > 0.01) {
      root.classList.remove("keyboard-fix-active");
      root.style.removeProperty("--keyboard-height");
      root.style.removeProperty("--keyboard-top");
      resizeComposerInput();
      return;
    }

    const nearBottom =
      messageList.scrollHeight -
      messageList.scrollTop -
      messageList.clientHeight < 80;

    root.style.setProperty(
      "--keyboard-height",
      `${Math.floor(vv.height)}px`
    );

    root.style.setProperty(
      "--keyboard-top",
      `${Math.round(vv.offsetTop)}px`
    );

    root.classList.add("keyboard-fix-active");

    resizeComposerInput();

    if (nearBottom) {
      messageList.scrollTop = messageList.scrollHeight;
    }
  }

  function scheduleKeyboardUpdate() {
    if (!frame) {
      frame = requestAnimationFrame(updateKeyboardViewport);
    }
  }

  function settleKeyboardViewport() {
    scheduleKeyboardUpdate();
    clearTimeout(settleTimer);
    settleTimer = setTimeout(scheduleKeyboardUpdate, 1000);
  }

  // Prevent Safari automatic scrolling before input focus.
  let opacityTimer = 0;
  let previousOpacity = "";

  function preventFocusScroll() {
    if (!opacityTimer) {
      previousOpacity = input.style.opacity;
    }

    input.style.opacity = "0";
    clearTimeout(opacityTimer);

    opacityTimer = setTimeout(() => {
      input.style.opacity = previousOpacity;
      opacityTimer = 0;
    }, 150);
  }

  input.addEventListener("pointerdown", (event) => {
    if (event.pointerType === "touch" &&
        document.activeElement !== input) {
      preventFocusScroll();
    }
  });

  input.addEventListener("focus", preventFocusScroll);

  vv.addEventListener("resize", settleKeyboardViewport);
  vv.addEventListener("scroll", scheduleKeyboardUpdate);
  window.addEventListener("resize", settleKeyboardViewport);
  window.addEventListener("scroll", scheduleKeyboardUpdate);
  document.addEventListener("focusin", settleKeyboardViewport);
  document.addEventListener("focusout", settleKeyboardViewport);

  settleKeyboardViewport();
}

resizeComposerInput();

input.addEventListener("keydown", (event) => {
  if (event.key !== "Enter" || event.shiftKey) return;

  // На телефонах Enter добавляет новую строку; отправка — кнопкой со стрелкой.
  if (window.matchMedia("(pointer: coarse)").matches) return;

  event.preventDefault();
  $("#chat-form").requestSubmit();
});

const PENDING_STATUS = "Модель готовит ответ…";

$("#chat-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const text = input.value.trim();
  const files = Array.from(fileInput.files || []);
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

  const error = filesError(files);
  if (error) {
    setStatus(error);
    return;
  }

  const attachmentLabel = files.map((file) => `📎 ${file.name}`).join("\n");
  const userItem = addMessage(
    "user",
    [messageText, attachmentLabel].filter(Boolean).join("\n"),
    new Date().toISOString(),
  );
  messageList.scrollTop = messageList.scrollHeight;
  input.value = "";
  resizeComposerInput();
  sendButton.disabled = true;
  const reasoningEffort = reasoningSelect.value || "low";
  setStatus(PENDING_STATUS);

  let delivered = false;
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
      result = await post("/api/chat", { message: messageText, reasoning_effort: reasoningEffort });
    }

    delivered = true;
    const answerItem = addMessage("assistant", result.text, new Date().toISOString());
    appendSources(answerItem, result.sources);
    scrollMessageToTop(answerItem);

    renderStats(await api("/api/history"));
    await loadBalance();
  } catch (error) {
    if (!delivered) {
      // Сообщение не ушло: убираем пузырь и возвращаем текст в поле.
      userItem.remove();
      input.value = text;
      resizeComposerInput();
    }
    setStatus(error.message);
  } finally {
    // История сессии изменилась: кэш переключения между чатами устарел.
    historyCache.clear();
    sendButton.disabled = false;
    if (statusEl.textContent === PENDING_STATUS) setStatus("");
    input.focus();
  }
});

// --- Запуск ---------------------------------------------------------------
async function enterChat() {
  await api("/api/me");
  signedIn = true;
  const csrfCookie = document.cookie
    .split("; ")
    .find((part) => part.startsWith("chat_web_csrf="));
  csrfToken = csrfCookie ? csrfCookie.slice("chat_web_csrf=".length) : "";

  loginView.classList.add("hidden");
  chatView.classList.remove("hidden");
  await Promise.all([loadSessions(), loadHistory()]);
  await Promise.all([loadModels(currentModel), loadBalance()]);

  const manualFocus =
      window.visualViewport &&
    window.matchMedia("(pointer: coarse)").matches;

  if (!manualFocus) {
    input.focus();
  }
}

window.onTelegramAuth = async (user) => {
  try {
    loginError.classList.add("hidden");
    await post("/api/auth/telegram", { data: user });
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

init();