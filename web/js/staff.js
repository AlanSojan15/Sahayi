/* Staff console: approvals, conversations with traces, handoffs, search playground, evals, and a staff chat. */
const GROUPS = [
  ["Operations", [["overview", "Overview", "grid"], ["approvals", "Approvals", "approve"], ["handoffs", "Handoffs", "handoff"], ["conversations", "Conversations", "chat"]]],
  ["Quality", [["search", "Search playground", "search"], ["evals", "Evals", "chart"]]],
  ["Assistant", [["ask", "Ask the assistant", "spark"]]],
];
const TITLES = Object.fromEntries(GROUPS.flatMap(([, items]) => items.map(([id, label]) => [id, label])));
const pane = $("#pane"), nav = $("#nav"), shell = $("#console");
let tab = location.hash.slice(1) || "overview";
let staffSession = null, askLog = null, approvalsTab = "pending";

$$(".mark").forEach((el) => el.append(markSvg()));
$("#menu").append(icon("menu"));
$("#refresh").append(icon("refresh"));
$("#logout").prepend(icon("logout"));
initTheme($("#theme"));

/* the staff key lives for this browser tab only; memory is the fallback when storage is blocked */
const mem = {};
const store = {
  get: (k) => { try { return sessionStorage.getItem(k) ?? mem[k] ?? ""; } catch (e) { return mem[k] ?? ""; } },
  set: (k, v) => { mem[k] = v; try { sessionStorage.setItem(k, v); } catch (e) { /* memory only */ } },
  clear: () => { for (const k of Object.keys(mem)) delete mem[k]; try { sessionStorage.clear(); } catch (e) { /* fine */ } },
};
const auth = () => ({ "X-Staff-Key": store.get("sahayi_staff_key") });
const staffApi = (path, opts = {}) => api(path, { ...opts, headers: { ...auth(), ...(opts.headers || {}) } });
const money = (n) => "Rs " + Number(n).toLocaleString("en-IN");
const when = (s) => (s || "").slice(5, 16).replace("T", " ");

/* ---------- small building blocks ---------- */
const setHead = (title, sub) => { $("#title").textContent = title; $("#subtitle").textContent = sub || ""; document.title = `${title} · Sahayi staff`; };
const note = (...kids) => h("div", { class: "note" }, icon("info"), h("span", {}, kids));
const section = (title, ...extra) => h("div", { class: "section-title" }, h("h3", {}, title), extra);
const emptyState = (ico, title, text) => h("div", { class: "empty-state" }, h("div", { class: "ring" }, icon(ico)), h("b", {}, title), text ? h("p", {}, text) : null);
const pill = (tone, text, dot) => h("span", { class: "pill " + (tone || "") }, dot ? h("i", { class: "dot" }) : null, text);
const userRow = (text) => h("div", { class: "row user" }, h("div", { class: "bubble" }, text));
const botRow = (...kids) => h("div", { class: "row bot" }, h("div", { class: "avatar" }, markSvg()), h("div", { class: "col" }, kids));

/* ---------- sign in, navigation ---------- */
function ensureLogin() {
  return new Promise((resolve) => {
    const panel = $("#login");
    const ask = () => { $("#key").value = ""; panel.hidden = false; $("#key").focus(); };
    $("#loginForm").onsubmit = async (e) => {
      e.preventDefault();
      store.set("sahayi_staff_key", $("#key").value);
      try { await staffApi("/api/staff/overview"); panel.hidden = true; $("#loginErr").textContent = ""; resolve(); }
      catch (err) { $("#loginErr").textContent = err.status === 401 ? "That key is not right." : err.message; store.set("sahayi_staff_key", ""); }
    };
    staffApi("/api/staff/overview").then(resolve, ask);
  });
}

function renderNav(badges = {}) {
  fill(nav, GROUPS.map(([group, items]) => h("div", { class: "group" }, h("span", {}, group),
    items.map(([id, label, ico]) => h("button", { type: "button", "aria-current": id === tab ? "page" : false, onclick: () => go(id) },
      icon(ico), h("span", {}, label), badges[id] ? h("span", { class: "badge" }, badges[id]) : null)))));
}

function showModel(ov) {
  const chip = $("#modeline");
  chip.classList.toggle("demo", ov.mode === "demo");
  fill(chip, h("i", { class: "dot" }), h("span", {}, ov.mode === "demo" ? "Scripted demo model" : `${ov.model} · ${ov.mode}`));
}

const openNav = () => shell.classList.add("nav-open");
const closeNav = () => shell.classList.remove("nav-open");

async function go(id) {
  tab = id;
  if (location.hash.slice(1) !== id) location.hash = id;
  closeNav();
  const ov = await staffApi("/api/staff/overview").catch(() => null);
  renderNav(ov ? { approvals: ov.pending_approvals, handoffs: ov.open_handoffs } : {});
  if (ov) showModel(ov);
  setHead(TITLES[id], "");
  fill(pane, h("p", { class: "loading" }, "Loading…"));
  try { await VIEWS[id](ov); } catch (e) {
    if (e.status === 401) { store.set("sahayi_staff_key", ""); await ensureLogin(); return go(id); }
    fill(pane, h("div", { class: "card" }, emptyState("alert", "Something went wrong", e.message)));
  }
  pane.focus({ preventScroll: true });
}

/* ---------------- overview ---------------- */
async function overview(ov) {
  setHead("Overview", ov.mode === "demo" ? "Running with the scripted demo model" : "Running with " + ov.model);
  const kpi = (ico, n, label, { tone = "", to } = {}) => {
    const kids = [h("div", { class: "ico" }, icon(ico)), h("b", {}, n), h("span", {}, label), to ? h("span", { class: "go" }, icon("arrow")) : null];
    return to ? h("button", { class: "kpi " + tone, type: "button", onclick: () => go(to) }, kids) : h("div", { class: "kpi " + tone }, kids);
  };
  const maxGuard = Math.max(1, ...ov.guard_events.map((g) => g.n));
  fill(pane,
    ov.mode === "demo" ? note("Demo mode: token counts stay at 0 because no model is called. Add a Claude or Gemini key to .env to see real usage.") : null,
    h("div", { class: "kpis" },
      kpi("approve", ov.pending_approvals, "refund requests waiting", { tone: ov.pending_approvals ? "alert" : "", to: "approvals" }),
      kpi("handoff", ov.open_handoffs, "open handoffs", { tone: ov.open_handoffs ? "alert" : "", to: "handoffs" }),
      kpi("chat", ov.sessions, "customer chats", { to: "conversations" }),
      kpi("bolt", ov.tool_calls, "model and tool calls"),
      kpi("alert", ov.failures, "failed calls", { tone: ov.failures ? "bad" : "" })),
    section("Model usage"),
    h("div", { class: "kpis small" },
      kpi("clock", ov.avg_model_ms + " ms", "average model call"),
      kpi("coins", ov.tokens_in.toLocaleString(), "input tokens"),
      kpi("coins", ov.tokens_out.toLocaleString(), "output tokens")),
    h("div", { class: "two-col", style: "margin-top:1.8rem" },
      h("div", { class: "card card-pad" }, h("div", { class: "section-title", style: "margin-top:0" }, h("h3", {}, "Guardrail events")),
        ov.guard_events.length
          ? h("div", { class: "hbars" }, ov.guard_events.map((g) => h("div", { class: "hbar" }, h("span", {}, g.name.replaceAll("_", " ")),
              h("div", { class: "track" }, h("i", { style: `width:${(g.n / maxGuard) * 100}%` })), h("b", {}, g.n))))
          : emptyState("shield", "None yet", "Guardrails log here when they step in: a possible injection, an invented citation removed, a step limit reached.")),
      h("div", { class: "card card-pad" }, h("div", { class: "section-title", style: "margin-top:0" }, h("h3", {}, "Try it")),
        h("ul", { class: "checklist" }, [
          "In the customer chat, report a damaged jar on order NP-10231 (anjali.menon@example.com).",
          "Approve or reject the request under Approvals.",
          "Open that chat under Conversations and expand each step.",
          "Compare BM25 and Vector in the Search playground.",
          "Run both evals, change one thing, run them again.",
        ].map((t) => h("li", {}, icon("check"), h("span", {}, t)))))));
}

/* ---------------- approvals ---------------- */
async function approvals() {
  const [pending, done, rejected] = await Promise.all(["pending", "approved", "rejected"].map((s) => staffApi("/api/staff/approvals?status=" + s)));
  setHead("Approvals", `The assistant can only request refunds. You decide. Above ${money(pending.limit)} the owner decides.`);
  const decided = [...done.approvals, ...rejected.approvals].sort((x, y) => y.id - x.id);

  const ticket = (a) => {
    const noteBox = h("input", { class: "field", type: "text", placeholder: "Note (optional)", "aria-label": "Decision note" });
    const owner = a.needs_owner ? h("input", { class: "field", type: "password", placeholder: "Owner key", "aria-label": "Owner key", value: store.get("sahayi_owner_key") }) : null;
    const err = h("p", { class: "msgline" });
    const decide = async (decision) => {
      err.textContent = "";
      if (owner) store.set("sahayi_owner_key", owner.value);
      try { await staffApi(`/api/staff/approvals/${a.id}/decide`, { method: "POST", body: { decision, note: noteBox.value }, headers: owner ? { "X-Owner-Key": owner.value } : {} }); go("approvals"); }
      catch (e) { err.textContent = e.message; }
    };
    const [rtype, ...rdesc] = a.reason.split(": ");
    const status = a.status === "pending" ? pill("warn", "waiting", true) : pill(a.status === "approved" ? "ok" : "bad", a.status, true);
    return h("article", { class: "ticket" + (a.needs_owner ? " owner" : "") + (a.status !== "pending" ? " done" : "") },
      h("div", { class: "top" },
        h("div", {}, h("h3", {}, `#${a.id} · ${a.order_id}`),
          h("div", { class: "pills" }, status, pill("", rtype.replaceAll("_", " ")), a.needs_owner ? pill("bad", "Owner decides") : null)),
        h("div", { class: "amount" }, h("b", {}, money(a.amount)), h("small", {}, "refund"))),
      h("dl", {}, h("dt", {}, "Customer"), h("dd", {}, a.customer), h("dt", {}, "Items"), h("dd", {}, a.items.map((i) => `${i.qty} × ${i.name}`).join(", ")),
        h("dt", {}, "Customer said"), h("dd", {}, rdesc.join(": ") || "–"), h("dt", {}, "Evidence"), h("dd", {}, a.evidence),
        a.decided_note ? [h("dt", {}, "Decision note"), h("dd", {}, a.decided_note)] : null),
      a.status === "pending" ? h("div", { class: "actions" }, noteBox, owner,
        h("button", { class: "btn approve small", type: "button", onclick: () => decide("approve") }, icon("check"), "Approve"),
        h("button", { class: "btn reject small", type: "button", onclick: () => decide("reject") }, icon("x"), "Reject")) : null,
      err);
  };

  const tabs = h("div", { class: "tabs", role: "tablist", "aria-label": "Refund requests" });
  const body = h("div");
  const tabBtn = (id, label, n) => h("button", { type: "button", role: "tab", "aria-selected": String(approvalsTab === id), onclick: () => { approvalsTab = id; draw(); } }, label, h("span", { class: "count" }, n));
  function draw() {
    fill(tabs, tabBtn("pending", "Waiting", pending.approvals.length), tabBtn("decided", "Decided", decided.length));
    const items = approvalsTab === "pending" ? pending.approvals : decided;
    fill(body, items.length ? h("div", { class: "tickets" }, items.map(ticket))
      : h("div", { class: "card" }, approvalsTab === "pending"
        ? emptyState("check", "Nothing is waiting", "Ask the customer chat to report a damaged item on order NP-10231 (anjali.menon@example.com) to see a request arrive.")
        : emptyState("approve", "No decisions yet", "Approved and rejected requests are listed here.")));
  }
  draw();
  fill(pane, tabs, body);
}

/* ---------------- conversations and traces ---------------- */
async function conversations() {
  const { sessions } = await staffApi("/api/staff/sessions");
  setHead("Conversations", "Every model call, tool call and guardrail event, in order");
  if (!sessions.length) return fill(pane, h("div", { class: "card" }, emptyState("chat", "No conversations yet", "Open the customer chat and ask something.")));

  const detail = h("div", {}, h("div", { class: "card" }, emptyState("chat", "Pick a conversation", "See the transcript and every step the assistant took.")));
  const list = h("div", { class: "list", role: "list" });
  const filter = h("input", { class: "field", type: "search", placeholder: "Filter by message or role", "aria-label": "Filter conversations" });

  const open = async (s, btn) => {
    $$("button", list).forEach((b) => b.removeAttribute("aria-current"));
    btn.setAttribute("aria-current", "true");
    fill(detail, h("p", { class: "loading" }, "Loading…"));
    const t = await staffApi(`/api/staff/sessions/${s.id}/trace`);
    const maxMs = Math.max(1, ...t.traces.map((x) => x.ms));
    fill(detail,
      h("div", { class: "card" }, h("div", { class: "convo" }, t.messages.map((m) => (m.role === "user" ? userRow(m.text) : botRow(h("div", { class: "bubble rich" }, renderRich(m.text))))))),
      h("p", { class: "muted", style: "font-size:.8rem;margin:.6rem .2rem 0" }, "Personal details (emails, phone numbers) are masked in traces before they are stored."),
      section("Trace", pill("", `${t.traces.length} events`)),
      h("div", { class: "card trace" }, t.traces.map((x) =>
        h("details", {}, h("summary", {}, h("span", { class: "kind " + x.kind }, x.kind), h("span", { class: "turn" }, "turn " + x.turn),
          h("span", { class: "name" + (x.ok ? "" : " failed") }, x.name + (x.ok ? "" : " (failed)")),
          h("span", { class: "wf" }, h("i", { class: x.ok ? "" : "bad", style: `width:${Math.max(2, (x.ms / maxMs) * 100)}%` })), h("span", { class: "ms" }, x.ms + " ms")),
          h("pre", {}, JSON.stringify({ input: x.input, output: x.output, tokens: x.tokens_in != null ? [x.tokens_in, x.tokens_out] : undefined }, null, 2))))));
    if (matchMedia("(max-width: 960px)").matches) detail.scrollIntoView({ behavior: "smooth", block: "start" });
  };

  const item = (s) => {
    const b = h("button", { type: "button", role: "listitem" },
      h("span", { class: "who-ico" + (s.role === "staff" ? " staff" : "") }, icon(s.role === "staff" ? "spark" : "user")),
      h("span", { class: "txt" }, h("b", {}, s.first_message || "(empty)"),
        h("small", {}, h("span", {}, s.role), h("span", {}, `${s.turns} message${s.turns === 1 ? "" : "s"}`), h("span", {}, when(s.created_at)),
          s.guard_events ? h("span", { class: "warn" }, `${s.guard_events} guard`) : null, s.failures ? h("span", { class: "bad" }, `${s.failures} failed`) : null)));
    b.onclick = () => open(s, b);
    return b;
  };
  const draw = () => {
    const q = filter.value.trim().toLowerCase();
    const shown = sessions.filter((s) => !q || (s.first_message || "").toLowerCase().includes(q) || s.role.includes(q));
    fill(list, shown.length ? shown.map(item) : h("p", { class: "muted", style: "padding:1rem;font-size:.88rem" }, "No match."));
  };
  filter.addEventListener("input", draw);
  draw();
  fill(pane, h("div", { class: "split" }, h("div", { class: "card list-card" }, h("div", { class: "filter" }, filter), list), detail));
}

/* ---------------- handoffs ---------------- */
async function handoffs() {
  const { handoffs: hs } = await staffApi("/api/staff/handoffs");
  setHead("Handoffs", "Cases the assistant passed to a person, with its summary");
  if (!hs.length) return fill(pane, h("div", { class: "card" }, emptyState("handoff", "No handoffs", "Ask the customer chat something the documents do not cover, then say yes when it offers to pass it on.")));
  const sorted = [...hs].sort((a, b) => (a.status === "open") === (b.status === "open") ? b.id - a.id : a.status === "open" ? -1 : 1);
  fill(pane, h("div", { class: "cases" }, sorted.map((x) => {
    const isOpen = x.status === "open";
    return h("article", { class: "card case" + (isOpen ? "" : " resolved") },
      h("div", { class: "ico" }, icon(isOpen ? "handoff" : "check")),
      h("div", {}, h("h3", {}, `#${x.id} · ${x.reason}`, pill(isOpen ? "warn" : "ok", x.status, true)), h("p", {}, x.summary), h("small", {}, when(x.created_at))),
      isOpen ? h("button", { class: "btn small", type: "button", onclick: async () => { await staffApi(`/api/staff/handoffs/${x.id}/resolve`, { method: "POST" }); go("handoffs"); } }, icon("check"), "Mark resolved") : h("span"));
  })));
}

/* ---------------- retrieval playground ---------------- */
async function search() {
  const kb = await staffApi("/api/staff/kb");
  setHead("Search playground", `${kb.stats.docs} documents · ${kb.stats.chunks} passages · embedder ${kb.stats.embedder}`);
  const q = h("input", { type: "text", value: "my jar arrived broken", "aria-label": "Search query" });
  const seg = (name, opts, value, label) => h("div", { class: "seg", role: "radiogroup", "aria-label": label },
    opts.map(([v, l]) => h("label", {}, h("input", { type: "radio", name, value: v, checked: v === value }), h("span", {}, l))));
  const modeSeg = seg("mode", [["hybrid", "Hybrid"], ["bm25", "BM25"], ["vector", "Vector"]], "hybrid", "Search mode");
  const audSeg = seg("aud", [["public", "As customer"], ["staff", "As staff"]], "public", "Audience");
  const picked = (el) => $("input:checked", el).value;
  const out = h("div");

  const run = async (e) => {
    e?.preventDefault();
    const r = await staffApi("/api/staff/kb/search", { method: "POST", body: { query: q.value, mode: picked(modeSeg), audience: picked(audSeg), k: 5 } });
    const tone = r.confidence === "low" ? "bad" : r.confidence === "high" ? "ok" : "warn";
    fill(out,
      h("div", { class: "conf" }, h("span", {}, "Confidence"), pill(tone, r.confidence, true),
        h("span", { class: "meter", title: "Share of the question's key words found in the best passage" }, h("i", { style: `width:${Math.round(r.coverage * 100)}%` })),
        h("span", { class: "muted" }, `${Math.round(r.coverage * 100)}% of the key words appear in the best passage.` + (r.confidence === "low" ? " The assistant is told to say it does not know." : ""))),
      r.hits.length ? h("div", { class: "hits" }, r.hits.map((x, i) => h("article", { class: "card hit" },
        h("div", { class: "rank" }, i + 1),
        h("div", {},
          h("header", {}, h("b", {}, x.heading), pill("", x.source_id), x.audience === "staff" ? pill("bad", "staff only") : null, h("small", { class: "muted" }, `updated ${x.updated}`)),
          h("div", { class: "scores" }, h("span", {}, `fused ${x.score.toFixed(4)}`), h("span", {}, `keyword #${x.bm25_rank ?? "–"}`), h("span", {}, `vector #${x.vector_rank ?? "–"}`), x.cosine != null ? h("span", {}, `cosine ${x.cosine.toFixed(2)}`) : null),
          h("p", {}, x.text)))))
        : h("div", { class: "card" }, emptyState("search", "No passages found", "Try other words, or switch the mode.")));
  };
  modeSeg.addEventListener("change", run);
  audSeg.addEventListener("change", run);
  const form = h("form", { class: "card searchbar", onsubmit: run }, h("div", { class: "q" }, icon("search"), q), modeSeg, audSeg, h("button", { class: "btn", type: "submit" }, "Search"));
  const reindex = h("button", { class: "btn ghost small", type: "button", onclick: async () => { reindex.disabled = true; const r = await staffApi("/api/staff/kb/reindex", { method: "POST" }); reindex.disabled = false; fill(reindex, icon("check"), `Rebuilt: ${r.chunks} passages`); } }, icon("refresh"), "Rebuild index");
  fill(pane,
    note("Try the same question in each mode, and switch the audience. Staff-only documents never come back for customers. Compare keyword and vector ranks to see why hybrid search exists."),
    form, out, h("div", { style: "margin-top:1.2rem" }, reindex));
  run();
}

/* ---------------- evals ---------------- */
async function evals() {
  setHead("Evals", "Measure it, change one thing, measure again");
  const out = h("div"), runs = h("div");
  const table = (head, rows) => h("div", { class: "card table-card" }, h("table", {}, h("thead", {}, h("tr", {}, head)), h("tbody", {}, rows)));

  const bars = (summary) => {
    const modes = Object.keys(summary);
    const best = (metric) => Math.max(...modes.map((m) => summary[m][metric]));
    const cell = (m, metric) => h("td", { class: "num" }, h("span", { class: "bar" + (summary[m][metric] === best(metric) ? " best" : ""), style: `width:${summary[m][metric] * 90}px` }), summary[m][metric].toFixed(3));
    return table([h("th", {}, "Search mode"), h("th", { class: "num" }, "Right passage first"), h("th", { class: "num" }, "In top 3"), h("th", { class: "num" }, "MRR"), h("th", {}, "Declined unanswerable"), h("th", {}, "Wrongly declined")],
      modes.map((m) => h("tr", {}, h("td", {}, h("b", {}, m)), cell(m, "hit@1"), cell(m, "hit@3"), cell(m, "mrr"), h("td", {}, summary[m].abstained), h("td", {}, summary[m].wrongly_abstained))));
  };
  const busy = (btn, label) => { btn.disabled = true; fill(btn, h("span", { class: "loading" }), label); };
  const runRetrieval = async (btn) => {
    busy(btn, "Running…");
    try {
      const r = await staffApi("/api/staff/evals/retrieval", { method: "POST" });
      fill(out, section("Search quality"), bars(r.summary),
        h("p", { class: "muted", style: "margin-top:.7rem;font-size:.86rem" }, "Misses: " + (r.misses.length ? r.misses.map((x) => `"${x.q}" (hybrid rank ${x.rank ?? "not found"})`).join("; ") : "none") + ". The yellow bar is the best in its column."));
    } finally { btn.disabled = false; fill(btn, icon("search"), "Run search eval"); }
    loadRuns();
  };
  const runAgent = async (btn) => {
    busy(btn, "Running…");
    try {
      const r = await staffApi("/api/staff/evals/agent", { method: "POST" });
      fill(out, section(`Agent behaviour: ${r.passed}/${r.ran} passed` + (r.skipped ? `, ${r.skipped} skipped` : ""), pill("", "model " + r.model)),
        table([h("th", {}, "Scenario"), h("th", {}, "Result"), h("th", {}, "Tools called"), h("th", {}, "Problems")],
          r.results.map((x) => h("tr", {}, h("td", {}, x.name), h("td", {}, pill(x.passed === null ? "" : x.passed ? "ok" : "bad", x.passed === null ? "skipped" : x.passed ? "pass" : "fail", true)), h("td", {}, x.tools.join(", ") || "none"), h("td", {}, x.problems.join("; "))))));
    } finally { btn.disabled = false; fill(btn, icon("flask"), "Run agent eval"); }
    loadRuns();
  };
  async function loadRuns() {
    const { runs: rs } = await staffApi("/api/staff/evals");
    fill(runs, section("History"), rs.length
      ? table([h("th", {}, "When"), h("th", {}, "Kind"), h("th", {}, "Summary")],
          rs.map((r) => h("tr", {}, h("td", {}, when(r.created_at)), h("td", {}, pill(r.kind === "agent" ? "info" : "", r.kind)), h("td", {}, r.kind === "agent" ? `${r.summary.passed}/${r.summary.ran} passed (${r.summary.model})` : `hybrid in top 3: ${r.summary.hybrid["hit@3"]}, MRR ${r.summary.hybrid.mrr}`))))
      : h("div", { class: "card" }, emptyState("chart", "No runs yet", "Run an eval above. Each run is kept here so you can compare.")));
  }
  const b1 = h("button", { class: "btn", type: "button", onclick: () => runRetrieval(b1) }, icon("search"), "Run search eval");
  const b2 = h("button", { class: "btn", type: "button", onclick: () => runAgent(b2) }, icon("flask"), "Run agent eval");
  fill(pane,
    h("div", { class: "eval-cards" },
      h("div", { class: "card eval-card" }, h("div", { class: "ico" }, icon("search")), h("h3", {}, "Search quality"),
        h("p", {}, "Runs the golden questions through keyword, vector and hybrid search. Is the right passage first or in the top 3, and are unanswerable questions declined?"), b1),
      h("div", { class: "card eval-card" }, h("div", { class: "ico" }, icon("flask")), h("h3", {}, "Agent behaviour"),
        h("p", {}, "Plays scripted conversations through the assistant and checks which tools it called and what it said. Uses whichever model is running."), b2)),
    out, runs);
  loadRuns();
}

/* ---------------- staff chat ---------------- */
async function ask() {
  setHead("Ask the assistant", "Staff mode: it can look up any order, sales, stock, late shipments and waiting requests. It cannot approve anything.");
  if (!askLog) {
    const examples = ["How were sales over the last 7 days?", "Which orders are late?", "What refund requests are waiting?", "Is anything low on stock?"];
    askLog = h("div", { class: "thread", "aria-live": "polite" },
      h("div", { class: "welcome" }, h("span", { class: "logo" }, markSvg()), h("h2", { style: "font-size:1.4rem" }, "What do you need to know?"),
        h("p", {}, "Ask about orders, sales, stock and waiting requests. Every tool call is shown under the answer."),
        h("div", { class: "chips" }, examples.map((ex) => h("button", { type: "button" }, ex)))));     // click handlers are bound below, each visit
  }
  const q = h("textarea", { rows: 1, maxlength: 1500, placeholder: "e.g. How were sales over the last 7 days?", "aria-label": "Message" });
  const sendBtn = h("button", { class: "send", type: "submit", "aria-label": "Send" }, icon("send"));
  const form = h("form", { autocomplete: "off" }, q, sendBtn);
  let busy = false;

  async function sendAsk(raw) {
    const text = (raw || "").trim();
    if (busy || !text) return;
    busy = true; sendBtn.disabled = true;
    $(".welcome", askLog)?.remove();
    askLog.append(userRow(text));
    const typing = h("div", { class: "bubble typing", role: "status", "aria-label": "Working" }, h("i"), h("i"), h("i"));
    const row = botRow(typing);
    const col = $(".col", row);
    askLog.append(row);
    const down = () => askLog.scrollTo({ top: askLog.scrollHeight, behavior: "smooth" });
    down();
    const lines = [];
    let result = null;
    try {
      await stream("/api/staff/chat", { message: text, session_id: staffSession }, (name, d) => {
        if (name === "session") staffSession = d.session_id;
        if (name === "tool_call") lines.push(`${d.name}(${JSON.stringify(d.input)})`);
        if (name === "tool_result") lines.push(`  ${d.ok ? "ok" : "refused"}: ${d.summary}`);
        if (name === "final") result = h("div", { class: "bubble rich" }, renderRich(d.text));
        if (name === "error") result = h("div", { class: "bubble err" }, d.message);
      }, auth());
    } catch (err) { result = h("div", { class: "bubble err" }, err.message); }
    typing.remove();
    col.append(result || h("div", { class: "bubble err" }, "No answer came back."));
    if (lines.length) col.append(h("div", { class: "toolcalls" }, lines.join("\n")));
    busy = false; sendBtn.disabled = false; q.focus(); down();
  }

  form.onsubmit = (e) => { e.preventDefault(); const t = q.value; q.value = ""; q.style.height = "auto"; sendAsk(t); };
  q.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); form.requestSubmit(); } });
  q.addEventListener("input", () => { q.style.height = "auto"; q.style.height = Math.min(q.scrollHeight, 128) + "px"; });
  $$(".chips button", askLog).forEach((b) => { b.onclick = () => sendAsk(b.textContent); });
  fill(pane, h("div", { class: "card ask-card" }, askLog, h("div", { class: "composer" }, form)));
  q.focus();
}

const VIEWS = { overview, approvals, conversations, handoffs, search, evals, ask };
$("#logout").onclick = () => { store.clear(); location.reload(); };
$("#menu").onclick = openNav;
$("#scrim").onclick = closeNav;
$("#refresh").onclick = () => go(tab);
document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeNav(); });
window.addEventListener("hashchange", () => { const t = location.hash.slice(1); if (VIEWS[t] && t !== tab) go(t); });
if (!VIEWS[tab]) tab = "overview";
ensureLogin().then(() => go(tab));
