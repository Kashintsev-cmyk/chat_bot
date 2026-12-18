"use strict";

// Диагностика раскладки. Подгружается из app.js только при ?layout-debug.
(() => {
  const root = document.documentElement;
  root.classList.add("layout-debug");

  const style = document.createElement("style");
  style.textContent = `
    .layout-debug #sessions-sidebar { outline: 2px solid #ff4d4d; }
    .layout-debug #sessions-sidebar .brand-mark { outline: 1px solid #36d9e8; }
    .layout-debug #sessions-sidebar .brand-name { outline: 1px solid #4d8dff; }
    .layout-debug #sessions-sidebar #new-session { outline: 1px solid #ff8c42; }
    .layout-debug-panel {
      position: fixed; z-index: 99999; right: 8px;
      bottom: max(8px, env(safe-area-inset-bottom)); left: 8px;
      max-height: 40vh; overflow: auto; margin: 0; padding: 8px;
      border: 1px solid #888; border-radius: 8px; color: #fff;
      background: rgb(0 0 0 / 90%); font: 10px/1.35 monospace;
      white-space: pre-wrap; overflow-wrap: anywhere;
    }`;
  document.head.append(style);

  const panel = document.createElement("pre");
  panel.className = "layout-debug-panel";
  panel.setAttribute("aria-label", "Диагностика мобильной раскладки");
  document.body.append(panel);

  const selectors = [
    "#sessions-sidebar", ".sidebar-brand-info .brand-mark",
    ".sidebar-brand-info .brand-name", "#new-session",
  ];

  const update = () => {
    const lines = [`viewport: ${innerWidth} × ${innerHeight}`];
    for (const selector of selectors) {
      const element = document.querySelector(selector);
      if (!element) continue;
      const rect = element.getBoundingClientRect();
      const computed = getComputedStyle(element);
      lines.push(
        `${selector}: ${Math.round(rect.x)},${Math.round(rect.y)} `
        + `${Math.round(rect.width)}×${Math.round(rect.height)} `
        + `display=${computed.display} flex=${computed.flex} `
        + `hidden=${element.classList.contains("hidden")}`,
      );
    }
    panel.textContent = lines.join("\n");
  };

  window.addEventListener("resize", update);
  const observer = new MutationObserver(update);
  for (const selector of selectors) {
    const element = document.querySelector(selector);
    if (element) observer.observe(element, { attributes: true, attributeFilter: ["class", "style"] });
  }
  update();
})();
