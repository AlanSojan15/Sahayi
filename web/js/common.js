/* Small helpers shared by both pages. No framework, no build step. */
const $ = (sel, el = document) => el.querySelector(sel);
const $$ = (sel, el = document) => [...el.querySelectorAll(sel)];

/** Build an element. Text is always inserted as text, never as HTML, so nothing a user types can inject markup. */
function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === false || v == null) continue;
    if (k === "class") el.className = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat(Infinity)) if (kid != null && kid !== false) el.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
  return el;
}

/** Replace an element's children; nested arrays and empty values are fine. */
function fill(el, ...kids) {
  el.replaceChildren(...kids.flat(Infinity).filter((k) => k != null && k !== false));
}

async function api(path, { method = "GET", body, headers = {} } = {}) {
  const res = await fetch(path, { method, headers: { "Content-Type": "application/json", ...headers }, body: body ? JSON.stringify(body) : undefined });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw Object.assign(new Error(data.error || `Request failed (${res.status})`), { status: res.status });
  return data;
}

/** POST and read the answer as server-sent events, calling onEvent(name, data) for each one. */
async function stream(path, body, onEvent, headers = {}) {
  const res = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json", ...headers }, body: JSON.stringify(body) });
  if (!res.ok) {
    const data = await res.json().catch(() => ({}));
    throw Object.assign(new Error(data.error || `Request failed (${res.status})`), { status: res.status });
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let cut;
    while ((cut = buffer.indexOf("\n\n")) >= 0) {
      const block = buffer.slice(0, cut);
      buffer = buffer.slice(cut + 2);
      const name = /^event: (.*)$/m.exec(block)?.[1];
      const data = /^data: (.*)$/m.exec(block)?.[1];
      if (name && data) onEvent(name, JSON.parse(data));
    }
  }
}

/* ---------- icons: simple stroke icons, drawn with paths only ---------- */
const ICONS = {
  grid: "M3 3h7v7H3z M14 3h7v7h-7z M14 14h7v7h-7z M3 14h7v7H3z",
  approve: "M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z M9 12l2 2 4-4",
  chat: "M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z",
  handoff: "M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2 M9 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8z M22 21v-2a4 4 0 0 0-3-3.87 M16 3.13a4 4 0 0 1 0 7.75",
  search: "M11 19a8 8 0 1 0 0-16 8 8 0 0 0 0 16z M21 21l-4.35-4.35",
  chart: "M3 3v18h18 M7 16v-4 M12 16V8 M17 16v-7",
  spark: "M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9z M19 16l.8 2.2L22 19l-2.2.8L19 22l-.8-2.2L16 19l2.2-.8z",
  send: "M22 2 11 13 M22 2l-7 20-4-9-9-4z",
  plus: "M12 5v14 M5 12h14",
  sun: "M12 17a5 5 0 1 0 0-10 5 5 0 0 0 0 10z M12 1v2 M12 21v2 M4.22 4.22l1.42 1.42 M18.36 18.36l1.42 1.42 M1 12h2 M21 12h2 M4.22 19.78l1.42-1.42 M18.36 5.64l1.42-1.42",
  moon: "M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z",
  logout: "M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4 M16 17l5-5-5-5 M21 12H9",
  package: "M21 16V8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16z M3.27 6.96 12 12.01l8.73-5.05 M12 22.08V12",
  truck: "M1 3h15v13H1z M16 8h4l3 3v5h-7z M5.5 21a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5z M18.5 21a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5z",
  refund: "M1 4v6h6 M3.51 15a9 9 0 1 0 2.13-9.36L1 10",
  leaf: "M11 20A7 7 0 0 1 9.8 6.1C15.5 5 17 4.48 19 2c1 2 2 4.18 2 8 0 5.5-4.78 10-10 10z M2 21c0-3 1.85-5.36 5.08-6",
  shield: "M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z",
  clock: "M12 22a10 10 0 1 0 0-20 10 10 0 0 0 0 20z M12 6v6l4 2",
  info: "M12 22a10 10 0 1 0 0-20 10 10 0 0 0 0 20z M12 16v-4 M12 8h.01",
  alert: "M10.29 3.86 1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z M12 9v4 M12 17h.01",
  refresh: "M23 4v6h-6 M1 20v-6h6 M3.51 9a9 9 0 0 1 14.85-3.36L23 10 M1 14l4.64 4.36A9 9 0 0 0 20.49 15",
  chev: "M9 18l6-6-6-6",
  arrow: "M5 12h14 M12 5l7 7-7 7",
  book: "M4 19.5A2.5 2.5 0 0 1 6.5 17H20 M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z",
  user: "M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2 M12 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8z",
  menu: "M3 6h18 M3 12h18 M3 18h18",
  check: "M20 6 9 17l-5-5",
  x: "M18 6 6 18 M6 6l12 12",
  bolt: "M13 2 3 14h9l-1 8 10-12h-9z",
  coins: "M12 2a9 3 0 1 0 0 6 9 3 0 1 0 0-6z M3 5v6c0 1.66 4 3 9 3s9-1.34 9-3V5 M3 11v6c0 1.66 4 3 9 3s9-1.34 9-3v-6",
  flask: "M9 3h6 M10 3v6L4 19a2 2 0 0 0 1.7 3h12.6a2 2 0 0 0 1.7-3L14 9V3 M7 15h10",
};

/** An inline SVG icon. Built with DOM calls, so no markup strings are parsed. */
function icon(name, cls = "") {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("class", ("i " + cls).trim());
  svg.setAttribute("aria-hidden", "true");
  const p = document.createElementNS(ns, "path");
  p.setAttribute("d", ICONS[name] || ICONS.info);
  svg.append(p);
  return svg;
}

/** The Sahayi mark: a pickle jar. Drawn in currentColor so it fits any background. */
function markSvg() {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 40 40");
  svg.setAttribute("aria-hidden", "true");
  const part = (tag, attrs) => { const el = document.createElementNS(ns, tag); for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v); svg.append(el); };
  part("rect", { x: 12, y: 5, width: 16, height: 6, rx: 2, fill: "currentColor" });
  part("path", { d: "M12 11h16l2.5 5.5V31a4 4 0 0 1-4 4h-13a4 4 0 0 1-4-4V16.5z", fill: "none", stroke: "currentColor", "stroke-width": 2.4, "stroke-linejoin": "round" });
  part("path", { d: "M14.5 24c2.5-2.6 4.5 2.6 7 0s3.2-2 4.2-1", fill: "none", stroke: "currentColor", "stroke-width": 2.4, "stroke-linecap": "round" });
  return svg;
}

/* ---------- theme: follows the system unless the viewer picks one ---------- */
function initTheme(btn) {
  const root = document.documentElement;
  const isDark = () => (root.dataset.theme ? root.dataset.theme === "dark" : matchMedia("(prefers-color-scheme: dark)").matches);
  const paint = () => {
    fill(btn, icon(isDark() ? "sun" : "moon"));
    btn.title = isDark() ? "Switch to light mode" : "Switch to dark mode";
    btn.setAttribute("aria-label", btn.title);
  };
  btn.addEventListener("click", () => {
    root.dataset.theme = isDark() ? "light" : "dark";
    try { localStorage.setItem("sahayi_theme", root.dataset.theme); } catch (e) { /* private window: fine */ }
    paint();
  });
  matchMedia("(prefers-color-scheme: dark)").addEventListener?.("change", paint);
  paint();
}

/* ---------- answers: a small, safe subset of Markdown (bold, lists, line breaks) plus citation chips ---------- */
function inlineRich(s, chip) {
  const out = [];
  for (const part of s.split(/(\*\*[^*\n]+\*\*|\[[a-z0-9-]+#\d+\])/)) {
    if (!part) continue;
    let m;
    if ((m = /^\*\*([^*]+)\*\*$/.exec(part))) out.push(h("strong", {}, m[1]));
    else if ((m = /^\[([a-z0-9-]+#\d+)\]$/.exec(part))) { const c = chip && chip(m[1]); if (c) out.push(c); }
    else out.push(part);
  }
  return out;
}

function renderRich(text, chip) {
  const blocks = [];
  let para = null, list = null;
  for (const raw of String(text || "").split("\n")) {
    const line = raw.trimEnd();
    if (!line.trim()) { para = null; list = null; continue; }
    const ul = /^\s*[-*•]\s+(.*)$/.exec(line), ol = /^\s*\d+[.)]\s+(.*)$/.exec(line), hd = /^#{1,4}\s+(.*)$/.exec(line);
    if (ul || ol) {
      const tag = ul ? "UL" : "OL";
      if (!list || list.tagName !== tag) { list = h(tag.toLowerCase()); blocks.push(list); }
      para = null;
      list.append(h("li", {}, inlineRich((ul || ol)[1], chip)));
    } else if (hd) {
      para = null; list = null;
      blocks.push(h("p", {}, h("strong", {}, inlineRich(hd[1], chip))));
    } else {
      list = null;
      if (!para) { para = h("p"); blocks.push(para); } else para.append(h("br"));
      para.append(...inlineRich(line, chip));
    }
  }
  return blocks;
}
