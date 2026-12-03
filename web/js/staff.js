/* Staff console: approvals, conversations with traces, handoffs, search playground, evals, and a staff chat. */
const TABS = [["overview", "Overview"], ["approvals", "Approvals"], ["conversations", "Conversations"], ["handoffs", "Handoffs"], ["search", "Search playground"], ["evals", "Evals"], ["ask", "Ask the assistant"]];
const pane = $("#pane"), nav = $("#nav");
let tab = location.hash.slice(1) || "overview";
let staffSession = null;
$("#mark").append(markSvg());

const key = () => sessionStorage.getItem("sahayi_staff_key") || "";
const auth = () => ({ "X-Staff-Key": key() });
const staffApi = (path, opts = {}) => api(path, { ...opts, headers: { ...auth(), ...(opts.headers || {}) } });
const money = (n) => "Rs " + Number(n).toLocaleString("en-IN");

function ensureLogin() {
  return new Promise((resolve) => {
    const dlg = $("#login");
    const ask = () => { $("#key").value = ""; dlg.showModal(); };
    $("#loginForm").onsubmit = async (e) => {
      e.preventDefault();
      sessionStorage.setItem("sahayi_staff_key", $("#key").value);
      try { await staffApi("/api/staff/overview"); dlg.close(); resolve(); }
      catch (err) { $("#loginErr").textContent = err.status === 401 ? "That key is not right." : err.message; sessionStorage.removeItem("sahayi_staff_key"); }
    };
    staffApi("/api/staff/overview").then(resolve, ask);
  });
}

function renderNav(badges = {}) {
  fill(nav, ...TABS.map(([id, label]) =>
    h("button", { type: "button", "aria-current": id === tab ? "page" : false, onclick: () => go(id) }, h("span", {}, label), badges[id] ? h("span", { class: "badge" }, badges[id]) : null)));
}

async function go(id) {
  tab = id; location.hash = id;
  const ov = await staffApi("/api/staff/overview").catch(() => null);
  renderNav(ov ? { approvals: ov.pending_approvals, handoffs: ov.open_handoffs } : {});
  if (ov) $("#modeline").textContent = ov.mode === "demo" ? "Scripted demo model" : ov.model;
  fill(pane, h("p", {}, "Loading..."));
  try { await VIEWS[id](ov); } catch (e) {
    if (e.status === 401) { sessionStorage.removeItem("sahayi_staff_key"); await ensureLogin(); return go(id); }
    fill(pane, h("p", { class: "msgline" }, e.message));
  }
  pane.focus({ preventScroll: true });
}

const heading = (title, sub) => h("header", {}, h("h2", {}, title), sub ? h("p", {}, sub) : null);

/* ---------------- overview ---------------- */
async function overview(ov) {
  const stat = (n, label, alert) => h("div", { class: "stat" + (alert && n > 0 ? " alert" : "") }, h("b", {}, n), h("span", {}, label));
  fill(pane, 
    heading("Overview", ov.mode === "demo" ? "Running with the scripted demo model" : "Running with " + ov.model),
    h("div", { class: "stats" }, stat(ov.pending_approvals, "refund requests waiting", true), stat(ov.open_handoffs, "open handoffs", true), stat(ov.sessions, "customer chats"),
      stat(ov.tool_calls, "model and tool calls"), stat(ov.failures, "failed calls", true)),
    h("div", { class: "stats" }, stat(ov.avg_model_ms + " ms", "average model call"), stat(ov.tokens_in.toLocaleString(), "input tokens"), stat(ov.tokens_out.toLocaleString(), "output tokens")),
    ov.mode === "demo" ? h("p", { class: "note" }, "Token counts stay at 0 in demo mode because no model is called. With a Claude or Gemini key they fill in from the API's usage numbers.") : null,
    h("h3", { style: "margin:0 0 .5rem" }, "Guardrail events"),
    ov.guard_events.length
      ? h("div", { class: "table-wrap" }, h("table", {}, h("tr", {}, h("th", {}, "Event"), h("th", { class: "num" }, "Count")), ...ov.guard_events.map((g) => h("tr", {}, h("td", {}, g.name), h("td", { class: "num" }, g.n)))))
      : h("p", { style: "color:var(--muted)" }, "None yet. Guardrails log here when they step in: a possible injection, an invented citation removed, a step limit reached."));
}

/* ---------------- approvals ---------------- */
async function approvals() {
  const [pending, done] = await Promise.all([staffApi("/api/staff/approvals?status=pending"), staffApi("/api/staff/approvals?status=approved")]);
  const rejected = await staffApi("/api/staff/approvals?status=rejected");
  const ticket = (a) => {
    const note = h("input", { type: "text", placeholder: "Note (optional)", "aria-label": "Decision note" });
    const owner = a.needs_owner ? h("input", { type: "password", placeholder: "Owner key", "aria-label": "Owner key", value: sessionStorage.getItem("sahayi_owner_key") || "" }) : null;
    const err = h("p", { class: "msgline" });
    const decide = async (decision) => {
      err.textContent = "";
      if (owner) sessionStorage.setItem("sahayi_owner_key", owner.value);
      try { await staffApi(`/api/staff/approvals/${a.id}/decide`, { method: "POST", body: { decision, note: note.value }, headers: owner ? { "X-Owner-Key": owner.value } : {} }); go("approvals"); }
      catch (e) { err.textContent = e.message; }
    };
    const [rtype, ...rdesc] = a.reason.split(": ");
    return h("article", { class: "ticket" + (a.needs_owner ? " owner" : "") + (a.status !== "pending" ? " done" : "") },
      h("h3", {}, `#${a.id} ${a.order_id}`, h("span", { class: "pill" }, rtype.replaceAll("_", " ")), a.needs_owner ? h("span", { class: "pill bad" }, "Owner decides") : null, a.status !== "pending" ? h("span", { class: "pill " + (a.status === "approved" ? "ok" : "bad") }, a.status) : null, h("span", { class: "amount" }, money(a.amount))),
      h("dl", {}, h("dt", {}, "Customer"), h("dd", {}, a.customer), h("dt", {}, "Items"), h("dd", {}, a.items.map((i) => `${i.qty} x ${i.name}`).join(", ")),
        h("dt", {}, "Customer said"), h("dd", {}, rdesc.join(": ") || "-"), h("dt", {}, "Evidence"), h("dd", {}, a.evidence), a.decided_note ? [h("dt", {}, "Decision note"), h("dd", {}, a.decided_note)] : null),
      a.status === "pending" ? h("div", { class: "actions" }, note, owner, h("button", { class: "btn small", type: "button", onclick: () => decide("approve") }, "Approve"), h("button", { class: "btn ghost small", type: "button", onclick: () => decide("reject") }, "Reject")) : null, err);
  };
  fill(pane, heading("Refund requests", `The assistant can only request. You decide. Above ${money(pending.limit)} the owner decides.`),
    pending.approvals.length ? pending.approvals.map(ticket) : h("p", { class: "note" }, "Nothing is waiting. Ask the customer chat to report a damaged item on order NP-10231 (anjali.menon@example.com) to see one arrive."),
    done.approvals.length + rejected.approvals.length ? [h("h3", { style: "margin:1.5rem 0 .6rem" }, "Decided"), [...done.approvals, ...rejected.approvals].sort((x, y) => y.id - x.id).map(ticket)] : null);
}

/* ---------------- conversations and traces ---------------- */
async function conversations() {
  const { sessions } = await staffApi("/api/staff/sessions");
  const detail = h("div", {}, h("p", { style: "color:var(--muted)" }, "Pick a conversation to see every step the assistant took."));
  const list = h("div", { class: "list", role: "list" });
  const open = async (s, btn) => {
    $$("button", list).forEach((b) => b.removeAttribute("aria-current")); btn.setAttribute("aria-current", "true");
    const t = await staffApi(`/api/staff/sessions/${s.id}/trace`);
    const maxMs = Math.max(1, ...t.traces.map((x) => x.ms));
    fill(detail, 
      h("div", { class: "transcript" }, t.messages.map((m) => h("div", { class: m.role }, m.text))),
      h("p", { class: "note" }, "Personal details (emails, phone numbers) are masked in traces before they are stored."),
      h("div", { class: "trace" }, t.traces.map((x) =>
        h("details", {}, h("summary", {}, h("span", { class: "kind " + x.kind }, x.kind), h("span", {}, "turn " + x.turn), h("span", { class: "name" }, x.name + (x.ok ? "" : " (failed)")),
          h("span", { class: "wf" }, h("i", { class: x.ok ? "" : "bad", style: `width:${Math.max(2, x.ms / maxMs * 100)}%` })), h("span", { class: "ms" }, x.ms + " ms")),
          h("pre", {}, JSON.stringify({ input: x.input, output: x.output, tokens: x.tokens_in != null ? [x.tokens_in, x.tokens_out] : undefined }, null, 2))))));
  };
  sessions.forEach((s) => { const b = h("button", { type: "button" }, (s.first_message || "(empty)").slice(0, 60), h("small", {}, `${s.role} - ${s.turns} message${s.turns === 1 ? "" : "s"} - ${s.created_at.slice(5, 16).replace("T", " ")}${s.guard_events ? " - " + s.guard_events + " guard" : ""}${s.failures ? " - " + s.failures + " failed" : ""}`)); b.onclick = () => open(s, b); list.append(b); });
  fill(pane, heading("Conversations", "Every model call, tool call and guardrail event, in order"), sessions.length ? h("div", { class: "split" }, list, detail) : h("p", { class: "note" }, "No conversations yet. Open the customer chat and ask something."));
}

/* ---------------- handoffs ---------------- */
async function handoffs() {
  const { handoffs: hs } = await staffApi("/api/staff/handoffs");
  const row = (x) => h("tr", {}, h("td", {}, "#" + x.id), h("td", {}, h("span", { class: "pill " + (x.status === "open" ? "warn" : "ok") }, x.status)), h("td", {}, h("b", {}, x.reason), h("br"), x.summary), h("td", {}, x.created_at.slice(5, 16).replace("T", " ")),
    h("td", {}, x.status === "open" ? h("button", { class: "btn small", type: "button", onclick: async () => { await staffApi(`/api/staff/handoffs/${x.id}/resolve`, { method: "POST" }); go("handoffs"); } }, "Mark resolved") : null));
  fill(pane, heading("Handoffs", "Cases the assistant passed to a person, with its summary"),
    hs.length ? h("div", { class: "table-wrap" }, h("table", {}, h("tr", {}, h("th", {}, "Case"), h("th", {}, "Status"), h("th", {}, "Summary"), h("th", {}, "When"), h("th", {})), ...hs.map(row))) : h("p", { class: "note" }, "No handoffs. Ask the customer chat something the documents do not cover, then say yes when it offers to pass it on."));
}

/* ---------------- retrieval playground ---------------- */
async function search() {
  const kb = await staffApi("/api/staff/kb");
  const q = h("input", { type: "text", value: "my jar arrived broken", "aria-label": "Search query" });
  const mode = h("select", { "aria-label": "Mode" }, ["hybrid", "bm25", "vector"].map((m) => h("option", { value: m }, m)));
  const aud = h("select", { "aria-label": "Audience" }, h("option", { value: "public" }, "as a customer"), h("option", { value: "staff" }, "as staff"));
  const out = h("div");
  const run = async (e) => {
    e?.preventDefault();
    const r = await staffApi("/api/staff/kb/search", { method: "POST", body: { query: q.value, mode: mode.value, audience: aud.value, k: 5 } });
    fill(out, h("p", {}, "Confidence ", h("span", { class: "pill " + (r.confidence === "low" ? "bad" : r.confidence === "high" ? "ok" : "warn") }, r.confidence), ` (${Math.round(r.coverage * 100)}% of the question's key words appear in the best passage). `, r.confidence === "low" ? "The assistant is told to say it does not know." : ""),
      r.hits.map((x, i) => h("article", { class: "hit" }, h("header", {}, h("b", {}, `${i + 1}. ${x.heading}`), h("span", { class: "pill" }, x.source_id), x.audience === "staff" ? h("span", { class: "pill bad" }, "staff only") : null, h("span", { class: "why" }, `updated ${x.updated}`)),
        h("div", { class: "why" }, `fused score ${x.score.toFixed(4)} | keyword rank ${x.bm25_rank ?? "-"} | vector rank ${x.vector_rank ?? "-"}${x.cosine != null ? ` (cosine ${x.cosine.toFixed(2)})` : ""}`), h("p", {}, x.text))));
  };
  const form = h("form", { class: "row-form", onsubmit: run }, q, mode, aud, h("button", { class: "btn", type: "submit" }, "Search"));
  const reindex = h("button", { class: "btn ghost small", type: "button", onclick: async () => { const r = await staffApi("/api/staff/kb/reindex", { method: "POST" }); reindex.textContent = `Rebuilt: ${r.chunks} passages`; } }, "Rebuild index");
  fill(pane, heading("Search playground", `${kb.stats.docs} documents, ${kb.stats.chunks} passages, embedder ${kb.stats.embedder}`),
    h("p", { class: "note" }, "Try the same question in each mode, and with the audience switched to customer. Staff-only documents never come back for customers. Compare keyword and vector ranks to see why hybrid search exists."),
    form, out, h("div", { style: "margin-top:1rem" }, reindex));
  run();
}

/* ---------------- evals ---------------- */
async function evals() {
  const out = h("div"), runs = h("div");
  const bars = (summary) => {
    const modes = Object.keys(summary);
    const best = (metric) => Math.max(...modes.map((m) => summary[m][metric]));
    const cell = (m, metric) => h("td", { class: "num" }, h("span", { class: "bar" + (summary[m][metric] === best(metric) ? " best" : ""), style: `width:${summary[m][metric] * 90}px` }), summary[m][metric].toFixed(3));
    return h("div", { class: "table-wrap" }, h("table", {}, h("tr", {}, h("th", {}, "Search mode"), h("th", { class: "num" }, "Right passage first"), h("th", { class: "num" }, "In top 3"), h("th", { class: "num" }, "MRR"), h("th", {}, "Declined unanswerable"), h("th", {}, "Wrongly declined")),
      ...modes.map((m) => h("tr", {}, h("td", {}, h("b", {}, m)), cell(m, "hit@1"), cell(m, "hit@3"), cell(m, "mrr"), h("td", {}, summary[m].abstained), h("td", {}, summary[m].wrongly_abstained)))));
  };
  const runRetrieval = async (btn) => {
    btn.disabled = true;
    const r = await staffApi("/api/staff/evals/retrieval", { method: "POST" });
    btn.disabled = false;
    fill(out, h("h3", { style: "margin:1rem 0 .5rem" }, "Search quality"), bars(r.summary), h("p", { class: "note", style: "margin-top:.8rem" }, "Misses: " + (r.misses.length ? r.misses.map((x) => `"${x.q}" (hybrid rank ${x.rank ?? "not found"})`).join("; ") : "none") + ". Amber bar = best in column."));
    loadRuns();
  };
  const runAgent = async (btn) => {
    btn.disabled = true; btn.textContent = "Running...";
    const r = await staffApi("/api/staff/evals/agent", { method: "POST" });
    btn.disabled = false; btn.textContent = "Run agent eval";
    fill(out, h("h3", { style: "margin:1rem 0 .5rem" }, `Agent behaviour: ${r.passed}/${r.ran} passed` + (r.skipped ? `, ${r.skipped} skipped` : "")), h("p", { style: "color:var(--muted)" }, "Model: " + r.model),
      h("div", { class: "table-wrap" }, h("table", {}, h("tr", {}, h("th", {}, "Scenario"), h("th", {}, "Result"), h("th", {}, "Tools called"), h("th", {}, "Problems")),
        ...r.results.map((x) => h("tr", {}, h("td", {}, x.name), h("td", {}, h("span", { class: "pill " + (x.passed === null ? "" : x.passed ? "ok" : "bad") }, x.passed === null ? "skipped" : x.passed ? "pass" : "fail")), h("td", {}, x.tools.join(", ") || "none"), h("td", {}, x.problems.join("; ")))))));
    loadRuns();
  };
  async function loadRuns() {
    const { runs: rs } = await staffApi("/api/staff/evals");
    fill(runs, h("h3", { style: "margin:1.5rem 0 .5rem" }, "History"), rs.length ? h("div", { class: "table-wrap" }, h("table", {}, h("tr", {}, h("th", {}, "When"), h("th", {}, "Kind"), h("th", {}, "Summary")),
      ...rs.map((r) => h("tr", {}, h("td", {}, r.created_at.slice(5, 16).replace("T", " ")), h("td", {}, r.kind), h("td", {}, r.kind === "agent" ? `${r.summary.passed}/${r.summary.ran} passed (${r.summary.model})` : `hybrid in top 3: ${r.summary.hybrid["hit@3"]}, MRR ${r.summary.hybrid.mrr}`))))) : h("p", { style: "color:var(--muted)" }, "No runs yet."));
  }
  const b1 = h("button", { class: "btn", type: "button", onclick: () => runRetrieval(b1) }, "Run search eval");
  const b2 = h("button", { class: "btn ghost", type: "button", onclick: () => runAgent(b2) }, "Run agent eval");
  fill(pane, heading("Evals", "Measure it, change one thing, measure again"), h("div", { class: "row-form" }, b1, b2), out, runs);
  loadRuns();
}

/* ---------------- staff chat ---------------- */
async function ask() {
  const log = h("div", { class: "transcript", "aria-live": "polite" });
  const q = h("input", { type: "text", placeholder: "e.g. How were sales over the last 7 days?", "aria-label": "Message" });
  const form = h("form", { class: "row-form" }, q, h("button", { class: "btn", type: "submit" }, "Ask"));
  form.onsubmit = async (e) => {
    e.preventDefault();
    const text = q.value.trim(); if (!text) return; q.value = "";
    log.append(h("div", { class: "user" }, text));
    const bot = h("div", { class: "assistant" }, "Working...");
    log.append(bot);
    const lines = [];
    try {
      await stream("/api/staff/chat", { message: text, session_id: staffSession }, (name, d) => {
        if (name === "session") staffSession = d.session_id;
        if (name === "tool_call") lines.push(`${d.name}(${JSON.stringify(d.input)})`);
        if (name === "tool_result") lines.push(`   ${d.ok ? "ok" : "refused"}: ${d.summary}`);
        if (name === "final") fill(bot, d.text, lines.length ? h("pre", { style: "margin:.5rem 0 0;font-size:12px;color:var(--muted);white-space:pre-wrap" }, lines.join("\n")) : null);
        if (name === "error") bot.textContent = d.message;
      }, auth());
    } catch (err) { bot.textContent = err.message; }
  };
  fill(pane, heading("Ask the assistant", "Staff mode: it can look up any order, sales, stock, late shipments and waiting requests. It cannot approve anything."), form, log);
}

const VIEWS = { overview, approvals, conversations, handoffs, search, evals, ask };
$("#logout").onclick = () => { sessionStorage.clear(); location.reload(); };
window.addEventListener("hashchange", () => { const t = location.hash.slice(1); if (VIEWS[t] && t !== tab) go(t); });
if (!VIEWS[tab]) tab = "overview";
ensureLogin().then(() => go(tab));
