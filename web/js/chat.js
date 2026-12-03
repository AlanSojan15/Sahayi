/* Customer chat. Streams the agent's steps live, then the answer with clickable source chips. */
const thread = $("#thread"), box = $("#box"), form = $("#form"), sendBtn = $("#send");
let sessionId = null;
try { sessionId = localStorage.getItem("sahayi_session"); } catch (e) { /* no storage: a fresh chat each load */ }
let busy = false;

$$(".mark").forEach((el) => el.append(markSvg()));
sendBtn.append(icon("send"));
$("#reset").prepend(icon("plus"));
initTheme($("#theme"));

const STEP_LABELS = {
  search_knowledge: "Searching our policies",
  lookup_order: "Looking up your order",
  check_stock: "Checking stock",
  request_refund: "Sending a refund request to the team",
  request_cancellation: "Cancelling the order",
  handoff_to_human: "Passing this to the team",
};

/* Topic cards: a full question is sent straight away; a starter is put in the box for the customer to finish. */
const TOPICS = [
  { ico: "truck", title: "Track my order", sub: "Status and delivery dates", fill: "My order number is NP-" },
  { ico: "refund", title: "Refunds & returns", sub: "Damaged or wrong items", send: "How long do refunds take?" },
  { ico: "package", title: "What's in stock", sub: "Pickles, snacks, spices", send: "Is the Meen pickle in stock?" },
  { ico: "clock", title: "Festival orders", sub: "Delivery before the holidays", send: "Can I order for Christmas?" },
];
for (const t of TOPICS) {
  $("#topics").append(h("button", { class: "topic", type: "button", onclick: () => (t.send ? send(t.send) : prefill(t.fill)) },
    icon(t.ico), h("b", {}, t.title), h("small", {}, t.sub)));
}
$("#assure").append(
  h("div", {}, icon("shield"), h("span", {}, "Refunds are always approved by a person on our team, never by the assistant.")),
  h("div", {}, icon("clock"), h("span", {}, "Our team replies Monday to Saturday, 9 am to 6 pm India time.")));

function prefill(text) { box.value = text; autosize(); box.focus(); box.setSelectionRange(text.length, text.length); }
function scrollDown() { requestAnimationFrame(() => thread.scrollTo({ top: thread.scrollHeight, behavior: "smooth" })); }

const userRow = (text) => h("div", { class: "row user" }, h("div", { class: "bubble" }, text));
const botRow = (...kids) => h("div", { class: "row bot" }, h("div", { class: "avatar" }, markSvg()), h("div", { class: "col" }, kids));

/** The answer bubble. "[returns-and-refunds#4]" in the text becomes a chip that opens the source passage. */
function answerBubble(text, citations) {
  const byId = Object.fromEntries((citations || []).map((c) => [c.source_id, c]));
  const chip = (id) => {
    const c = byId[id];
    if (!c) return null;
    const b = h("button", { class: "cite", type: "button", "aria-expanded": "false", title: "Show the source passage" }, icon("book"), c.title + (c.section ? " · " + c.section : ""));
    b.addEventListener("click", () => toggleSource(b, c.source_id));
    return b;
  };
  return h("div", { class: "bubble rich" }, renderRich(text, chip));
}

async function toggleSource(chip, id) {
  if (chip._card) { chip._card.remove(); chip._card = null; chip.setAttribute("aria-expanded", "false"); return; }
  try {
    const s = await api("/api/source/" + encodeURIComponent(id));
    const card = h("div", { class: "source-card" }, h("b", {}, s.title), h("small", {}, `${s.heading} · updated ${s.updated}`), s.text);
    const host = chip.closest("li") || chip.closest("p");
    if (host.tagName === "LI") host.append(card); else host.after(card);
    chip._card = card;
    chip.setAttribute("aria-expanded", "true");
  } catch (e) { /* the chip stays; nothing to show */ }
}

async function send(raw) {
  const text = (raw || "").trim();
  if (busy || !text) return;
  busy = true; sendBtn.disabled = true;
  $("#welcome")?.remove();
  thread.append(userRow(text));

  const list = h("ul"), label = h("span", {}, "Working on it");
  const steps = h("details", { class: "steps live", open: true, hidden: true }, h("summary", {}, icon("chev", "chev"), label), list);
  const typing = h("div", { class: "bubble typing", role: "status", "aria-label": "Sahayi is typing" }, h("i"), h("i"), h("i"));
  const row = botRow(steps, typing);
  const col = $(".col", row);
  thread.append(row);
  scrollDown();

  const items = {};
  let answer = null, failed = null;
  try {
    await stream("/api/chat", { message: text, session_id: sessionId }, (name, d) => {
      if (name === "session") { sessionId = d.session_id; try { localStorage.setItem("sahayi_session", sessionId); } catch (e) { /* fine */ } }
      if (name === "tool_call") {
        const what = STEP_LABELS[d.name] || d.name;
        steps.hidden = false;
        items[d.id] = h("li", { class: "working" }, h("b", {}, what));
        list.append(items[d.id]);
        label.textContent = what + "…";
        scrollDown();
      }
      if (name === "tool_result" && items[d.id]) {
        items[d.id].className = d.ok ? "ok" : "refused";
        items[d.id].append(h("span", { class: "why" }, d.ok ? d.summary : "Not allowed: " + d.summary));
      }
      if (name === "final") answer = d;
      if (name === "error") failed = d.message;
    });
  } catch (e) { failed = e.message; }

  typing.remove();
  steps.classList.remove("live");
  const n = list.children.length;
  if (n === 0) steps.remove();
  else { steps.open = false; label.textContent = `How I got this · ${n} step${n > 1 ? "s" : ""}`; }
  col.prepend(answer ? answerBubble(answer.text, answer.citations) : h("div", { class: "bubble err" }, failed || "No answer came back. Please try again."));
  busy = false; sendBtn.disabled = false; box.focus(); scrollDown();
}

form.addEventListener("submit", (e) => { e.preventDefault(); const t = box.value; box.value = ""; autosize(); send(t); });
box.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); form.requestSubmit(); } });
box.addEventListener("input", autosize);
function autosize() { box.style.height = "auto"; box.style.height = Math.min(box.scrollHeight, 128) + "px"; }

$("#reset").addEventListener("click", () => { try { localStorage.removeItem("sahayi_session"); } catch (e) { /* fine */ } location.reload(); });

(async function start() {
  const cfg = await api("/api/config").catch(() => null);
  if (cfg) {
    if (cfg.mode === "demo") {
      const b = $("#banner");
      b.hidden = false;
      b.append(icon("info"), h("span", {}, h("b", {}, "Demo mode. "), "Answers come from scripted rules, not an AI model, so only the example questions work well. Add GEMINI_API_KEY or ANTHROPIC_API_KEY to .env for real answers."));
    }
    for (const ex of cfg.examples) $("#examples").append(h("button", { type: "button", onclick: () => send(ex) }, ex));
  }
  if (sessionId) {
    try {
      const hist = await api("/api/sessions/" + sessionId);
      if (hist.messages.length) $("#welcome")?.remove();
      for (const m of hist.messages) thread.append(m.role === "user" ? userRow(m.text) : botRow(answerBubble(m.text, [])));
      scrollDown();
    } catch (e) { try { localStorage.removeItem("sahayi_session"); } catch (_) { /* fine */ } sessionId = null; }
  }
})();
