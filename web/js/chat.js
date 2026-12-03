/* Customer chat. Streams the agent's steps, then the answer with clickable source chips. */
const thread = $("#thread"), box = $("#box"), form = $("#form"), sendBtn = $("#send");
let sessionId = localStorage.getItem("sahayi_session");
let busy = false;

$("#mark").append(markSvg());

const STEP_LABELS = {
  search_knowledge: "Searching our policies",
  lookup_order: "Looking up your order",
  check_stock: "Checking stock",
  request_refund: "Sending a refund request to the team",
  request_cancellation: "Cancelling the order",
  handoff_to_human: "Passing this to the team",
};

function scrollDown() { window.scrollTo({ top: document.body.scrollHeight, behavior: "smooth" }); }

function userMsg(text) { return h("div", { class: "msg user" }, text); }

/** Turn "[returns-and-refunds#4]" in the answer into clickable chips; plain paragraphs otherwise. */
function renderAnswer(text, citations) {
  const byId = Object.fromEntries((citations || []).map((c) => [c.source_id, c]));
  const box = h("div", { class: "msg bot" });
  for (const para of text.split(/\n{2,}/)) {
    const p = h("p");
    para.split(/(\[[a-z0-9-]+#\d+\])/).forEach((part) => {
      const m = /^\[([a-z0-9-]+#\d+)\]$/.exec(part);
      if (!m) return p.append(part);
      const c = byId[m[1]];
      if (!c) return;
      const chip = h("button", { class: "cite", type: "button", "aria-expanded": "false", title: "Show the source passage" }, c.title + (c.section ? " / " + c.section : ""));
      chip.addEventListener("click", () => toggleSource(chip, c.source_id));
      p.append(chip);
    });
    box.append(p);
  }
  return box;
}

async function toggleSource(chip, id) {
  const next = chip.parentElement.nextElementSibling;
  if (next && next.classList.contains("source-card") && next.dataset.id === id) { next.remove(); chip.setAttribute("aria-expanded", "false"); return; }
  try {
    const s = await api("/api/source/" + encodeURIComponent(id));
    const card = h("div", { class: "source-card", "data-id": id }, h("b", {}, s.title), h("small", {}, `${s.heading} - updated ${s.updated}`), "\n", s.text);
    chip.parentElement.after(card);
    chip.setAttribute("aria-expanded", "true");
  } catch (e) { /* the chip stays; nothing to show */ }
}

function stepsBox() {
  const list = h("ul");
  const box = h("details", { class: "steps live", open: true }, h("summary", {}, h("span", { class: "label" }, "Working"), h("span", { class: "dots" })), list);
  return { box, list, label: $(".label", box) };
}

async function send(text) {
  if (busy || !text.trim()) return;
  busy = true; sendBtn.disabled = true;
  $("#empty")?.remove();
  thread.append(userMsg(text));
  const steps = stepsBox();
  thread.append(steps.box);
  scrollDown();
  const rows = {};
  let answer = null, failed = null;
  try {
    await stream("/api/chat", { message: text, session_id: sessionId }, (name, d) => {
      if (name === "session") { sessionId = d.session_id; localStorage.setItem("sahayi_session", sessionId); }
      if (name === "tool_call") {
        const state = h("span", { class: "state" }, "working");
        rows[d.id] = state;
        steps.list.append(h("li", { "data-id": d.id }, state, h("span", {}, STEP_LABELS[d.name] || d.name)));
      }
      if (name === "tool_result") {
        const s = rows[d.id];
        if (s) { s.textContent = d.ok ? "done" : "refused"; s.className = "state " + (d.ok ? "ok" : "refused"); s.parentElement.append(h("span", {}, "- " + d.summary)); }
      }
      if (name === "final") answer = d;
      if (name === "error") failed = d.message;
    });
  } catch (e) { failed = e.message; }

  steps.box.classList.remove("live");
  const n = steps.list.children.length;
  if (n === 0) steps.box.remove();
  else { steps.box.open = false; steps.label.textContent = `How I got this (${n} step${n > 1 ? "s" : ""})`; $(".dots", steps.box).remove(); }
  if (answer) thread.append(renderAnswer(answer.text, answer.citations));
  else thread.append(h("div", { class: "msg bot err" }, h("p", {}, failed || "No answer came back. Please try again.")));
  busy = false; sendBtn.disabled = false; box.focus(); scrollDown();
}

form.addEventListener("submit", (e) => { e.preventDefault(); const t = box.value; box.value = ""; autosize(); send(t); });
box.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); form.requestSubmit(); } });
box.addEventListener("input", autosize);
function autosize() { box.style.height = "auto"; box.style.height = Math.min(box.scrollHeight, 128) + "px"; }

$("#reset").addEventListener("click", () => { localStorage.removeItem("sahayi_session"); location.reload(); });

(async function start() {
  const cfg = await api("/api/config").catch(() => null);
  if (cfg) {
    if (cfg.mode === "demo") {
      const b = $("#banner");
      b.hidden = false;
      b.append(h("b", {}, "Demo mode. "), "Answers come from scripted rules, not an AI model. Everything else (search, order tools, approvals) is real. Set ANTHROPIC_API_KEY to use Claude.");
    }
    for (const ex of cfg.examples) $("#examples").append(h("button", { type: "button", onclick: () => send(ex) }, ex));
  }
  if (sessionId) {
    try {
      const hist = await api("/api/sessions/" + sessionId);
      if (hist.messages.length) $("#empty")?.remove();
      for (const m of hist.messages) thread.append(m.role === "user" ? userMsg(m.text) : renderAnswer(m.text, []));
    } catch (e) { localStorage.removeItem("sahayi_session"); sessionId = null; }
  }
})();
