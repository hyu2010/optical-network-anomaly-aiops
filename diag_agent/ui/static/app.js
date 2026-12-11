// diag_agent GUI (doc 10): plays the stored diagnosis step by step and shows, for each step,
// the walk it made over the three-layer knowledge graph.
"use strict";

const $ = id => document.getElementById(id);
const esc = s => String(s == null ? "" : s).replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const fmtP = p => p == null ? "" : (p >= 1e-4 ? p.toFixed(5) : p.toExponential(1));
const api = async (url, opt) => { const r = await fetch(url, opt); const j = await r.json(); if (!r.ok) throw new Error(j.error || r.statusText); return j; };
const DECISION_KINDS = new Set(["root", "question", "check", "answer", "decision", "verify"]);

const S = { data: null, step: 0, timer: null, tab: "tree", kg: null, schema: null, extra: null };

// ====================================================================== loading
async function loadIncidents(select) {
  const list = await api("/diag/v1/ui/incidents");
  $("incident").innerHTML = list.length ? list.slice().reverse().map(i =>
    `<option value="${i.no}">${i.no} · ${esc(i.name)} · ${esc(i.cause || i.decision || "")}</option>`).join("") : "<option value=''>(no incident yet — run one)</option>";
  if (select) $("incident").value = select;
  if ($("incident").value) await loadIncident($("incident").value);
}

async function loadCatalogue() {
  const c = await api("/diag/v1/ui/catalogue");
  $("target").innerHTML =
    "<optgroup label='Scenarios'>" + c.scenarios.map(s => `<option value="${s.id}">${esc(s.label)}</option>`).join("") + "</optgroup>" +
    "<optgroup label='Fixture incidents'>" + c.fixtures.map(s => `<option value="${s.id}">${esc(s.label)}</option>`).join("") + "</optgroup>";
  const np = c.scenarios.find(s => s.id.includes("stale_restore"));
  if (np) $("target").value = np.id;
  $("llm").parentElement.title += ` (profile: ${c.llm_profile})`;
}

async function loadIncident(no) {
  S.data = await api(`/diag/v1/ui/incidents/${no}/steps`);
  S.extra = null;
  S.step = 0;
  $("slider").max = S.data.steps.length - 1;
  S.kg.setData(S.data.graph, S.data.layers);
  renderIncident();
  renderSteps();
  renderNotes();
  $("node-card").innerHTML = "";
  go(0);
}

async function run() {
  $("run").disabled = true;
  $("status").textContent = "replaying…";
  try {
    const un = $("unreachable").value.split(",").map(s => s.trim()).filter(Boolean);
    const r = await api("/diag/v1/ui/run", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ target: $("target").value, llm: $("llm").checked, unreachable: un }) });
    $("status").textContent = `incident ${r.incident_no}: ${r.decision}${r.committed ? " · " + r.committed : ""}`;
    await loadIncidents(r.incident_no);
  } catch (e) { $("status").textContent = "failed: " + e.message; }
  $("run").disabled = false;
}

// ====================================================================== steps
function hypName(h) {
  if (h === "NOTA") return "NOTA · none of these";
  const x = S.data.hypotheses[h];
  return x ? `${h} ${x.mode} @ ${x.location}` : h;
}

function renderSteps() {
  $("steps").innerHTML = S.data.steps.map(s => {
    const lead = Object.entries(s.posterior || {}).filter(([h]) => h !== "NOTA").sort((a, b) => b[1] - a[1])[0];
    const sub = s.kind === "check" && s.detail.acq && s.detail.acq.answer ? "→ " + s.detail.acq.answer.class
      : lead ? `${lead[0]} ${fmtP(lead[1])}` : "";
    const notes = (s.notifications || []).filter(n => n.kind !== "task").map(n => "✉ " + n.kind + (n.decision ? ` (${n.decision})` : "")).join(" ");
    return `<div class="step" data-i="${s.idx}"><div class="ic k-${s.kind}">${s.icon}</div><div>
      <div class="tt">${esc(s.title)}</div><div class="ss">+${s.t.toFixed(1)} s · ${esc(sub)}</div>
      ${notes ? `<div class="nt">${esc(notes)}</div>` : ""}</div></div>`;
  }).join("");
  for (const d of $("steps").children) d.onclick = () => go(+d.dataset.i);
}

function go(i) {
  if (!S.data) return;
  S.step = Math.max(0, Math.min(S.data.steps.length - 1, i));
  const s = S.data.steps[S.step];
  $("slider").value = S.step;
  $("stepno").textContent = `step ${S.step + 1} / ${S.data.steps.length}`;
  $("steptitle").textContent = s.title_full;
  [...$("steps").children].forEach((d, k) => { d.classList.toggle("on", k === S.step); d.classList.toggle("future", k > S.step); });
  const cur = $("steps").children[S.step];
  if (cur) cur.scrollIntoView({ block: "nearest" });
  renderTree();
  renderStep();
  S.kg.setFocus(s.focus, !$("showall").checked);
}

function play() {
  if (S.timer) { clearInterval(S.timer); S.timer = null; $("play").textContent = "▶ play"; return; }
  $("play").textContent = "⏸ pause";
  if (S.step >= S.data.steps.length - 1) go(0);
  S.timer = setInterval(() => { if (S.step >= S.data.steps.length - 1) play(); else go(S.step + 1); }, 1800);
}

// ====================================================================== diagnosis tree
function renderTree() {
  const s = S.data.steps[S.step], trace = $("trace").checked;
  const upto = s.tree_upto, cur = new Set(s.nodes);
  const nodes = S.data.tree.filter(n => +n.id.slice(1) <= upto && (trace || DECISION_KINDS.has(n.kind)));
  const ids = new Set(nodes.map(n => n.id)), byId = {};
  S.data.tree.forEach(n => byId[n.id] = n);
  const kids = {};
  for (const n of nodes) {
    let p = n.parent;
    while (p && !ids.has(p)) p = byId[p] ? byId[p].parent : null;
    (kids[p || ""] = kids[p || ""] || []).push(n);
  }
  // a check is "running" until the step that carries its answer
  const label = n => {
    let t = n.label;
    if (n.kind === "check" && !isAnswered(n, s)) t = t.replace(/✔ done.*$/, "⧗ running");
    return t;
  };
  const taken = n => n.kind !== "answer" || (n.taken && answeredBy(n) <= S.step);
  const rec = p => (kids[p] || []).map(n =>
    `<li class="${(n.kind === "answer" || n.kind === "pruned") && !taken(n) ? "planned" : ""}">
       <span class="n ${cur.has(n.id) ? "cur" : ""}" data-id="${n.id}"><span class="kd ${n.kind} ${n.detail.decision === "refine" ? "refine" : ""}">${n.kind}</span>${esc(answerLabel(n, label(n), taken(n)))}</span>
       ${kids[n.id] ? `<ul>${rec(n.id)}</ul>` : ""}</li>`).join("");
  $("tree").innerHTML = `<ul>${rec("")}</ul>`;
  for (const e of $("tree").querySelectorAll(".n")) e.onclick = () => showTreeNode(byId[e.dataset.id]);
  const c = $("tree").querySelector(".n.cur");
  if (c && S.tab === "tree") c.scrollIntoView({ block: "center" });
}

function stepOfNode(id) { return S.data.steps.findIndex(s => s.nodes.includes(id)); }
function answeredBy(n) { return stepOfNode(n.parent); }
function isAnswered(n, s) { return stepOfNode(n.id) <= s.idx; }
function answerLabel(n, text, taken) {
  if (n.kind !== "answer" || taken) return text;
  return text.replace(/\s+✔$/, "").replace(/^(\[\w\] \S+).*?(\(\d\.\d+:)/, "$1 $2");   // a planned branch: class and mass only
}

function showTreeNode(n) {
  $("node-card").innerHTML = `<h3>Tree node ${n.id} · ${n.kind}</h3><div class="card"><div class="small">${esc(n.label)}</div>
    <div class="kv" style="margin-top:6px"><div>cycle</div><div>${n.cycle}</div><div>agent clock</div><div>+${n.t_agent} s</div>
    ${n.mass != null ? `<div>mass</div><div>${n.mass}</div>` : ""}</div>
    <h4>detail</h4><pre class="json">${esc(JSON.stringify(n.detail, null, 1))}</pre></div>`;
}

// ====================================================================== inspector
function renderIncident() {
  const i = S.data.incident, chain = (i.chain || []).concat(i.leader ? [i.leader] : []);
  $("incident-card").innerHTML = `<div class="card inc"><b>Incident ${esc(i.no)}</b> · ${esc(i.name)}
    <span class="pill ${i.decision === "committed" ? "ok" : "warn"}">${esc(i.decision)}</span><span class="pill">${esc(i.status)}</span>
    <div class="small muted">base time ${esc(i.created_at)} · KB ${esc(i.kb_release)} · LLM ${esc(i.llm_profile)}</div>
    ${chain.length ? `<h4>cause chain</h4>${chain.map(c => `<div class="small">${c.grade ? `<span class="pill">${esc(c.grade)}</span>` : ""}
       ${nd("kb:" + c.mode, c.mode)} @ ${nd(c.location)} · P ${fmtP(c.p)}</div>`).join("")}` : ""}
    ${i.detail ? `<h4>summary</h4><div class="small">${esc(i.detail)}</div>` : ""}
    ${i.resolve_advice ? `<h4>resolve advice</h4><div class="small">${esc(i.resolve_advice)}</div>` : ""}</div>`;
  bindNd($("incident-card"));
}

function nd(id, text) { return `<a class="nd" data-nd="${esc(id)}">${esc(text || id)}</a>`; }
function bindNd(root) { for (const a of root.querySelectorAll("a.nd")) a.onclick = () => openNode(a.dataset.nd); }

function bars(post) {
  const rows = Object.entries(post || {}).sort((a, b) => b[1] - a[1]).filter(([h, p], k) => k < 7 || h === "NOTA");
  if (!rows.length) return "<div class='muted small'>no ledger yet</div>";
  const lead = rows.find(([h]) => h !== "NOTA");
  return rows.map(([h, p]) => `<div class="bar ${lead && h === lead[0] ? "lead" : ""}"><div class="lb" title="${esc(hypName(h))}">${esc(hypName(h))}</div>
    <div class="tr"><div class="fl" style="width:${Math.max(0.5, p * 100)}%"></div></div><div class="pv">${fmtP(p)}</div></div>`).join("");
}

function transcript(steps) {
  if (!steps || !steps.length) return "";
  return "<pre>" + steps.map(s =>
    `<span class="cmd">&lt;${esc(s.ne)}&gt; ${esc(s.command)}</span>${s.id && s.id !== "session" ? `   <span class="muted"># step ${esc(s.id)}</span>` : ""}\n` +
    (s.output ? esc(s.output) + "\n" : "") + (s.branch ? `<span class="br">  ⤷ ${esc(s.branch)}</span>\n` : "")).join("") + "</pre>";
}

function linesTable(d) {
  const lines = d.lines || [], hy = d.hypotheses || [];
  const keys = hy.filter(h => h.mode !== "cause not documented").map(h => `${h.mode}@${h.location}`);
  if (!lines.length) return "";
  return `<h4>generation lines</h4><table><tr><th>line</th>${hy.map(h => `<th class="num" title="${esc(h.label)}">${esc(h.id)}</th>`).join("")}<th class="num">residual</th></tr>` +
    lines.map(l => `<tr><td>${esc(l.line)}</td>` + (l.status === "ok"
      ? hy.map((h, k) => `<td class="num">${keys[k] && l.dist[keys[k]] != null ? l.dist[keys[k]].toFixed(3) : ""}</td>`).join("") + `<td class="num">${l.residual.toFixed(3)}</td>`
      : `<td colspan="${hy.length + 1}" class="muted">abstains: ${esc(l.reason || "")}</td>`) + "</tr>").join("") +
    `<tr><th>${d.split ? "share of the leader" : "prior"}</th>${hy.map(h => `<th class="num">${h.mass != null ? h.mass.toFixed(4) : ""}</th>`).join("")}<th></th></tr></table>` +
    `<div class="small" style="margin-top:4px">${hy.map(h => `<b>${esc(h.id)}</b> ${h.location ? nd("kb:" + h.mode, h.mode) + " @ " + nd(h.location) : esc(h.mode)} <span class="muted">${esc(h.label)}</span>`).join("<br>")}</div>` +
    (d.pruned && d.pruned.length ? `<h4>pruned</h4>${d.pruned.map(p => `<div class="small muted">✗ ${esc(p.key)}: ${esc(p.reason)}</div>`).join("")}` : "");
}

function renderStep() {
  const s = S.data.steps[S.step], d = s.detail;
  let h = `<h3><span class="pill" style="background:var(--c-${s.kind});color:#fff">${esc(s.kind)}</span>${esc(s.title)} <span class="muted">+${s.t.toFixed(1)} s</span></h3>`;
  h += `<div class="card"><h4 style="margin-top:0">ledger after this step</h4>${bars(s.posterior)}</div><div class="card">`;
  if (s.kind === "frame") {
    h += `<div class="kv"><div>onset</div><div>[${(d.onset || []).join(", ")}] s</div><div>quiet instruments</div><div>${d.quiet}</div></div>
      <h4>symptoms (bound occurrences)</h4>${(d.items || []).map(x => `<div class="small">${esc(x)}</div>`).join("")}
      <h4>services</h4>${(d.services || []).map(v => `<div class="small">${esc(v.id)} ${nd(v.service)} · ${esc(v.state)}</div>`).join("")}`;
    if ((d.context || []).length)
      h += `<h4>occurrences in the change window (data lake)</h4>` + d.context.map(c =>
        `<div class="small">${esc(c.type)} on ${nd(c.entity)} at ${c.t_s.toFixed(0)} s · <span class="muted">${esc(JSON.stringify(c.attrs))}</span></div>`).join("");
  } else if (s.kind === "generate") {
    h += linesTable(d);
  } else if (s.kind === "refine") {
    h += `<div class="small">The leader ${nd("kb:" + d.mode, d.mode)} @ ${nd(d.location)} holds the commit rule, but it is a
      <b>${esc((d.grade || "").toLowerCase())}</b>, not a root cause. The walk follows its cause links; the lines weigh the candidates;
      the leader's mass is split among them${d.residual > 0 ? ` and ${d.residual.toFixed(3)} stays on “cause not documented”` : " (its causes are declared complete)"}.</div>` + linesTable(d);
  } else if (s.kind === "winnow") {
    if ((d.questions || []).length) h += `<h4>questions already answered by the evidence</h4>` + d.questions.map(q =>
      `<div class="small">${esc(q.text)} — <b>${esc(q.answer)}</b> → ${esc((q.eliminates || []).join(", "))} out</div>`).join("");
    const terms = d.terms || [], top = Object.entries(s.posterior).filter(([x]) => x !== "NOTA").sort((a, b) => b[1] - a[1]).slice(0, 5).map(x => x[0]);
    if (terms.length) h += `<h4>likelihood terms (nats)</h4><table><tr><th>term</th><th class="num">τ</th>${top.map(t => `<th class="num" title="${esc(hypName(t))}">${t}</th>`).join("")}<th class="num">NOTA</th></tr>` +
      terms.map(t => `<tr><td title="${esc(t.declined || "")}">${esc(t.name)}${t.observed ? ` <span class="muted">= ${esc(t.observed)}</span>` : ""}${t.declined ? " <span class='pill warn'>declined</span>" : ""}</td>
        <td class="num">${t.tau}</td>${top.map(x => `<td class="num">${t.values[x] != null ? t.values[x] : ""}</td>`).join("")}<td class="num">${t.nota}</td></tr>`).join("") + "</table>";
  } else if (s.kind === "check") {
    const a = d.acq && d.acq.answer;
    h += `<div class="kv"><div>check</div><div>${nd("kb:" + d.check_id, d.check_id)} on ${nd(d.target)}</div>
      ${d.method ? `<div>method</div><div>${esc(d.method)} <span class="muted">${esc((d.acq && d.acq.script) || "")}</span> on ${nd(d.target_ne)}</div><div>observable</div><div>${esc(d.observable)}</div>` : ""}
      <div>value</div><div>${(d.bits || 0).toFixed(4)} bits · ${((d.effort_h || 0) * 60).toFixed(0)} min · ${(d.rate || 0).toFixed(1)} bits/h</div>
      <div>chosen because</div><div>${esc(d.why)} <span class="muted">(${esc(d.orchestrator || "advisor")})</span></div>
      <div>alternatives</div><div class="small">${esc(d.ranked || "")}</div></div>`;
    if (d.expects && Object.keys(d.expects).length) h += `<h4>what each hypothesis expects</h4>` +
      Object.entries(d.expects).map(([k, v]) => `<div class="small">${esc(hypName(k))} → <b>${esc(v)}</b></div>`).join("");
    h += `<h4>answer classes</h4>` + (d.answers || []).map(x => `<div class="small ${x.taken ? "taken" : "muted"}">${x.taken ? "✔" : "┄"} ${esc(x.label)}</div>`).join("");
    if (a) h += `<h4>answer</h4><div class="small"><span class="pill ok">${esc(a.class)}</span>${esc(a.detail)}</div>
      <h4>device session (read-only)</h4>${transcript(d.acq.steps)}
      <h4>occurrences bound by the binder (Option C)</h4>${(d.acq.occurrences || []).map(o => `<div class="small">${esc(o.occ_id)} <span class="muted">${esc(o.occ_kind)} · ${esc(o.type)} →</span> ${nd(o.entity)}</div>`).join("")}
      <h4>parsed fields</h4><pre class="json">${esc(JSON.stringify(a.attrs, null, 1))}</pre>`;
  } else if (s.kind === "commit" || s.kind === "decision") {
    const t = d.tests || {};
    h += Object.keys(t).length ? `<h4>commit rule</h4><table>${Object.entries(t).map(([k, v]) => `<tr><td>${esc(k)}</td><td>${v.ok ? "<span class='pill ok'>ok</span>" : "<span class='pill bad'>no</span>"}</td>
      <td>${esc(JSON.stringify(v.value))}</td><td class="muted">${esc(v.need)}</td></tr>`).join("")}</table>` : `<div class="small">${esc(s.title_full)}</div>`;
    if (s.kind === "commit" && S.data.incident.narration) h += `<h4>narration</h4><div class="small">${esc(S.data.incident.narration)}</div>`;
  } else if (s.kind === "verify") {
    h += `<div class="small">${esc(d.label)}</div>`;
    if (d.acq) h += `<h4>device session (read-only)</h4>${transcript(d.acq.steps)}<h4>parsed fields</h4><pre class="json">${esc(JSON.stringify(d.acq.answer.attrs, null, 1))}</pre>`;
  }
  if ((s.notifications || []).length) h += `<h4>ietf-incident notifications sent</h4>` + s.notifications.map(n =>
    `<div class="small">✉ <b>${esc(n.kind)}</b> ${esc(n.time)} ${n.decision ? `<span class="pill">${esc(n.decision)}</span>` : ""}<br><span class="muted">${esc((n.causes || []).join(" · "))}</span></div>`).join("");
  if (s.focus.edges.length) h += `<h4>walk over the knowledge graph in this step</h4>` + s.focus.edges.slice(0, 40).map(e =>
    `<div class="small">${nd(e.s)} <span class="muted">—${esc(e.p)}→</span> ${nd(e.o)}</div>`).join("");
  h += "</div>";
  $("step-card").innerHTML = h;
  bindNd($("step-card"));
}

async function openNode(id) {
  if (id.startsWith("occ:")) {
    const n = S.data.graph.nodes.find(x => x.id === id);
    $("node-card").innerHTML = `<h3>Occurrence (not in the map)</h3><div class="card"><b>${esc(n.label)}</b> <span class="pill">${esc(n.category)}</span>
      ${n.unresolved ? "<span class='pill bad'>resolves to no entity</span>" : ""}<div class="small">${esc(n.title)}</div>
      <div class="small muted" style="margin-top:6px">Held in its store and identified by the store's record id. The binder ties it to an entity and a type of the map;
      it is not a node of the knowledge graph (Option C).</div>
      <h4>bindings</h4>${S.data.graph.edges.filter(e => e.s === id).map(e => `<div class="small"><span class="muted">${esc(e.p)}</span> ${nd(e.o)}</div>`).join("")}</div>`;
    bindNd($("node-card"));
    return;
  }
  let n;
  try { n = await api("/diag/v1/kg/node?id=" + encodeURIComponent(id)); } catch (e) { return; }
  const out = n.edges.filter(e => e.dir === "out"), inn = n.edges.filter(e => e.dir === "in");
  $("node-card").innerHTML = `<h3>Knowledge-graph node</h3><div class="card"><b>${esc(n.id)}</b>
    <span class="pill">layer ${n.layer}</span><span class="pill">${esc(n.category)}</span>
    ${n.title ? `<div class="small">${esc(n.title)}</div>` : ""}
    <div class="small muted">${esc(n.types.join(", "))} · graph ${esc((n.named_graphs || []).join(", "))}</div>
    <button id="expand" style="margin:6px 0">show its neighbours in the graph</button>
    ${n.props.length ? `<h4>attributes</h4><table>${n.props.map(p => `<tr><td>${esc(p.p)}</td><td>${typeof p.v === "object"
      ? Object.entries(p.v).map(([k, v]) => `<span class="muted">${esc(k)}</span> ${esc(v)}`).join("<br>") : esc(p.v)}</td></tr>`).join("")}</table>` : ""}
    ${out.length ? `<h4>relations out</h4>${out.map(e => `<div class="small"><span class="muted">${esc(e.p)} →</span> ${nd(e.o)}</div>`).join("")}` : ""}
    ${inn.length ? `<h4>relations in</h4>${inn.map(e => `<div class="small">${nd(e.s)} <span class="muted">${esc(e.p)} →</span></div>`).join("")}` : ""}
    ${n.more_edges ? `<div class="muted small">… and ${n.more_edges} more</div>` : ""}</div>`;
  bindNd($("node-card"));
  $("expand").onclick = () => expand(n);
  if (S.tab === "kg") { S.kg.select(id); S.kg.center(id); }
}

async function expand(n) {            // add a node and its neighbours to the incident graph
  const have = new Set(S.data.graph.nodes.map(x => x.id).filter(x => !x.startsWith("occ:")));
  [n.id, ...n.edges.slice(0, 30).map(e => e.dir === "out" ? e.o : e.s)].forEach(x => have.add(x));
  const g = await api("/diag/v1/kg/subgraph", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ids: [...have] }) });
  const occ = S.data.graph.nodes.filter(x => x.id.startsWith("occ:"));
  const keep = S.data.graph.edges.filter(e => e.kind === "binding" || e.kind === "cause");
  S.data.graph = { nodes: g.nodes.concat(occ), edges: g.edges.concat(keep) };
  S.kg.setData(S.data.graph, S.data.layers);
  S.kg.setFocus(S.data.steps[S.step].focus, !$("showall").checked);
  tab("kg");
  S.kg.select(n.id); S.kg.center(n.id);
}

// ====================================================================== notifications, schema, tabs
function renderNotes() {
  $("notes").innerHTML = (S.data.notifications || []).map(n => {
    const body = n.payload["ietf-incident:incident-notification"] || n.payload["diag-agent-incident-ext:diagnosis-task-notification"] || {};
    const pc = ((body["probable-causes"] || {})["probable-cause"] || []).map(c => `${c["cause-name"].split(":").pop()} @ ${c["node-ref"]}`).join(" · ");
    return `<details class="note"><summary><b>#${n.seq} ${esc(n.kind)}</b>${esc(n.time)} <span class="muted">${esc(pc)}</span></summary>
      <pre class="json">${esc(JSON.stringify(n.payload, null, 1))}</pre></details>`;
  }).join("") || "<div class='muted'>no notification</div>";
}

async function loadSchema() {
  if (S.schemaLoaded) return;
  const sc = await api("/diag/v1/kg/schema");
  S.schemaLoaded = true;
  S.schema.setData({ nodes: sc.nodes, edges: sc.edges }, sc.layers);
  $("schema-legend").innerHTML = `<b>Schema</b>${sc.nodes.length} classes · named graphs: ${sc.named_graphs.map(g => esc(g.graph.split("/graph/")[1]) + " (" + g.triples + ")").join(", ")}<br>
    <i style="border-color:#8fa3b8;border-top-style:dotted"></i>subClassOf <i style="border-color:#2b8a3e;border-top-style:dashed"></i>kind of (a vocabulary of the RFC 9940 term)
    <i style="border-color:#74a7d6"></i>object property (domain → range)<br>
    Occurrences are not in the graph: ${sc.occurrence_kinds.map(k => esc(k.key)).join(", ")} stay in their stores and are bound by the application (Option C).`;
}

function tab(name) {
  S.tab = name;
  for (const b of $("tabs").querySelectorAll("button")) b.classList.toggle("on", b.dataset.tab === name);
  for (const p of document.querySelectorAll(".pane")) p.classList.toggle("on", p.id === "pane-" + name);
  $("traceBox").style.display = name === "tree" ? "" : "none";
  $("dimBox").style.display = name === "kg" ? "" : "none";
  $("search").style.display = name === "kg" || name === "schema" ? "" : "none";
  if (name === "kg" && !S.kgFitted && S.data) { S.kg.fit(); S.kgFitted = true; }
  if (name === "schema") loadSchema().then(() => { if (!S.schemaFitted) { S.schema.fit(); S.schemaFitted = true; } });
}

async function search(q) {
  const g = S.tab === "schema" ? S.schema : S.kg;
  if (!q) { g.mark([]); return; }
  const ql = q.toLowerCase();
  const local = g.nodes.filter(n => n.id.toLowerCase().includes(ql) || n.label.toLowerCase().includes(ql)).map(n => n.id);
  if (local.length || S.tab === "schema") { g.mark(local); return; }
  const hits = await api("/diag/v1/kg/search?q=" + encodeURIComponent(q));
  if (hits.length) openNode(hits[0].id);
}

// ====================================================================== start
window.addEventListener("DOMContentLoaded", async () => {
  S.kg = new LayerGraph($("kg"), { onSelect: n => openNode(n.id) });
  S.schema = new LayerGraph($("schema"), { rows: 9, onSelect: n => openNode(n.id) });
  $("kg-legend").innerHTML = `<b>This incident's part of the graph</b>
    <i style="border-color:#d9480f"></i>walk of the current step <i style="border-color:#5f3dc4;border-top-style:dashed"></i>hypothesis
    <i style="border-color:#c2255c"></i>cause link <i style="border-color:#9c36b5;border-top-style:dashed"></i>binding of an occurrence (Option C)
    <i style="border-color:#8fa3b8;border-top-style:dotted"></i>RFC 9940 term · scroll to zoom, drag to pan, double-click to fit, click a node to inspect`;
  for (const b of $("tabs").querySelectorAll("button")) b.onclick = () => tab(b.dataset.tab);
  $("run").onclick = run;
  $("incident").onchange = () => loadIncident($("incident").value);
  $("first").onclick = () => go(0);
  $("prev").onclick = () => go(S.step - 1);
  $("next").onclick = () => go(S.step + 1);
  $("last").onclick = () => go(S.data.steps.length - 1);
  $("play").onclick = play;
  $("slider").oninput = e => go(+e.target.value);
  $("trace").onchange = renderTree;
  $("showall").onchange = () => S.kg.setFocus(S.data.steps[S.step].focus, !$("showall").checked);
  $("search").onchange = e => search(e.target.value.trim());
  window.addEventListener("keydown", e => {
    if (["INPUT", "SELECT", "TEXTAREA"].includes(document.activeElement.tagName)) return;
    if (e.key === "ArrowRight") go(S.step + 1);
    if (e.key === "ArrowLeft") go(S.step - 1);
  });
  tab("tree");
  await loadCatalogue();
  await loadIncidents();
});
