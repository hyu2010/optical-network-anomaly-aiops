// Layered graph renderer (doc 10 §3): one horizontal band per layer, nodes grouped by category
// inside each band, pan and zoom, and an overlay that draws the walk of the current step.
"use strict";

const SVGNS = "http://www.w3.org/2000/svg";
const BAND_FILL = ["#eef2ff", "#e6f4ea", "#fff4e0", "#f3e8ff"];
const NODE_FILL = ["#dbe4ff", "#d3f0dc", "#ffe8c2", "#ead7fb"];
const NW = 158, NH = 22, GAPX = 12, GAPY = 6, ROWS = 7, PAD = 26, HEAD = 46;
const ORDER = {   // preferred left-to-right order of the categories of each layer
  0: [],
  1: ["ClientService", "NetworkElement", "OTUBoard", "SCCBoard", "OABoard", "FIUBoard", "Board", "Port", "OtuLink", "OmsSpan",
      "OchTunnel", "OduTunnel", "ManagementEndpoint", "ManagementSystem", "EquipmentType", "SoftwareRelease", "Condition", "class",
      "AlarmType", "LogEventType", "OccurrenceKind"],
  2: ["FaultMode", "KnownDefect", "Check", "Observable", "AcquisitionMethod", "MethodStep", "LocationRole", "ConsistencyRule"],
  3: ["alarm", "session", "controller-job", "device-reading", "config-change", "log-event", "controller-action"],
};

function el(name, attrs, parent) {
  const e = document.createElementNS(SVGNS, name);
  for (const k in attrs || {}) e.setAttribute(k, attrs[k]);
  if (parent) parent.appendChild(e);
  return e;
}

class LayerGraph {
  constructor(svg, opts) {
    this.svg = svg;
    this.opts = Object.assign({ onSelect: () => {}, rows: ROWS }, opts || {});
    this.view = { x: 0, y: 0, k: 1 };
    this.pos = {};
    this.nodes = [];
    this.edges = [];
    this._pan();
  }

  setData(graph, layers) {
    this.nodes = graph.nodes;
    this.edges = graph.edges;
    this.layers = layers;
    this.byId = {};
    for (const n of this.nodes) this.byId[n.id] = n;
    this.layout();
    this.draw();
    this.fit();
  }

  // ---------------------------------------------------------------- layout
  layout() {
    const rows = this.opts.rows;
    this.pos = {};
    this.bands = [];
    let y = 10, width = 600;
    for (const layer of this.layers) {
      const here = this.nodes.filter(n => n.layer === layer.id);
      const cats = {};
      for (const n of here) (cats[n.category] = cats[n.category] || []).push(n);
      const pref = ORDER[layer.id] || [];
      const names = Object.keys(cats).sort((a, b) => {
        const ia = pref.indexOf(a), ib = pref.indexOf(b);
        return (ia < 0 ? 99 : ia) - (ib < 0 ? 99 : ib) || a.localeCompare(b);
      });
      let x = PAD, maxRows = 1;
      const groups = [];
      for (const c of names) {
        const list = cats[c].sort((a, b) => a.label.localeCompare(b.label, undefined, { numeric: true }));
        const cols = Math.ceil(list.length / rows);
        const perCol = Math.ceil(list.length / cols);
        maxRows = Math.max(maxRows, perCol);
        list.forEach((n, i) => {
          const col = Math.floor(i / perCol), row = i % perCol;
          this.pos[n.id] = { x: x + col * (NW + GAPX), y: y + HEAD + row * (NH + GAPY), layer: layer.id };
        });
        groups.push({ name: c, x, n: list.length });
        x += cols * (NW + GAPX) + 22;
      }
      const h = HEAD + maxRows * (NH + GAPY) + 14;
      this.bands.push({ layer, y, h, groups });
      width = Math.max(width, x + PAD);
      y += h + 26;
    }
    this.size = { w: width, h: y };
    for (const b of this.bands) b.w = width;
  }

  // ---------------------------------------------------------------- drawing
  draw() {
    const svg = this.svg;
    svg.innerHTML = "";
    const defs = el("defs", {}, svg);
    const mk = el("marker", { id: "arrow", viewBox: "0 0 10 10", refX: 9, refY: 5, markerWidth: 6, markerHeight: 6, orient: "auto-start-reverse" }, defs);
    el("path", { d: "M0,0 L10,5 L0,10 z", fill: "#d9480f" }, mk);
    this.root = el("g", {}, svg);
    for (const b of this.bands) {
      el("rect", { x: 4, y: b.y, width: b.w - 8, height: b.h, rx: 8, fill: BAND_FILL[b.layer.id] || "#f1f3f5", stroke: "#cfd6de" }, this.root);
      el("text", { x: 16, y: b.y + 18, class: "band-label" }, this.root).textContent = b.layer.name;
      el("text", { x: 16 + b.layer.name.length * 7.6 + 14, y: b.y + 18, class: "band-note" }, this.root).textContent = b.layer.note || "";
      for (const g of b.groups)
        el("text", { x: g.x, y: b.y + 38, class: "grp-label" }, this.root).textContent = `${g.name} (${g.n})`;
    }
    this.gEdges = el("g", {}, this.root);
    this.gNodes = el("g", {}, this.root);
    this.gWalk = el("g", {}, this.root);
    this.edgeEls = [];
    for (const e of this.edges) {
      const a = this.pos[e.s], b = this.pos[e.o];
      if (!a || !b) continue;
      const p = el("path", { d: this.curve(a, b), class: "ge " + (e.kind || "") }, this.gEdges);
      const t = el("title", {}, p);
      t.textContent = `${e.s}  —${e.p}→  ${e.o}`;
      this.edgeEls.push({ e, p });
    }
    this.nodeEls = {};
    for (const n of this.nodes) {
      const p = this.pos[n.id];
      const g = el("g", { class: "gn", transform: `translate(${p.x},${p.y})` }, this.gNodes);
      el("rect", { width: NW, height: NH, fill: n.unresolved ? "#ffe3e3" : (NODE_FILL[n.layer] || "#fff") }, g);
      const t = el("text", { x: 6, y: 15 }, g);
      t.textContent = n.label.length > 25 ? n.label.slice(0, 24) + "…" : n.label;
      el("title", {}, g).textContent = `${n.id}${n.title ? "\n" + n.title : ""}`;
      g.addEventListener("click", ev => { ev.stopPropagation(); this.select(n.id); this.opts.onSelect(n); });
      g.addEventListener("mouseenter", () => this.hover(n.id, true));
      g.addEventListener("mouseleave", () => this.hover(n.id, false));
      this.nodeEls[n.id] = g;
    }
    this.apply();
  }

  curve(a, b) {
    const ax = a.x + NW / 2, bx = b.x + NW / 2;
    if (a.layer === b.layer) {                     // same band: arc along the band
      const ay = a.y + (a.y <= b.y ? NH : 0), by = b.y + (a.y <= b.y ? 0 : NH);
      if (Math.abs(a.x - b.x) < 2) return `M${a.x + NW},${a.y + NH / 2} C${a.x + NW + 26},${a.y + NH / 2} ${b.x + NW + 26},${b.y + NH / 2} ${b.x + NW},${b.y + NH / 2}`;
      const lift = Math.min(60, 14 + Math.abs(ax - bx) / 9);
      const top = Math.min(a.y, b.y) - lift;
      return `M${ax},${a.y} C${ax},${top} ${bx},${top} ${bx},${b.y}`;
    }
    const down = a.y < b.y;
    const ay = down ? a.y + NH : a.y, by = down ? b.y : b.y + NH;
    const my = (ay + by) / 2;
    return `M${ax},${ay} C${ax},${my} ${bx},${my} ${bx},${by}`;
  }

  hover(id, on) {
    for (const { e, p } of this.edgeEls)
      if (e.s === id || e.o === id) p.classList.toggle("hover", on);
  }

  select(id) {
    for (const k in this.nodeEls) this.nodeEls[k].classList.toggle("sel", k === id);
  }

  mark(ids) {            // search hits
    const set = new Set(ids || []);
    for (const k in this.nodeEls) this.nodeEls[k].classList.toggle("hit", set.has(k));
    const first = (ids || []).find(i => this.pos[i]);
    if (first) this.center(first);
  }

  // ---------------------------------------------------------------- focus: the walk of one step
  setFocus(focus, dimOthers) {
    this.focus = focus;
    const set = new Set((focus && focus.nodes) || []);
    const any = set.size > 0 && dimOthers;
    for (const k in this.nodeEls) {
      this.nodeEls[k].classList.toggle("focus", set.has(k));
      this.nodeEls[k].classList.toggle("dim", any && !set.has(k));
    }
    for (const { e, p } of this.edgeEls) p.classList.toggle("dim", any && !(set.has(e.s) && set.has(e.o)));
    this.gWalk.innerHTML = "";
    const seen = new Set();
    for (const e of (focus && focus.edges) || []) {
      const a = this.pos[e.s], b = this.pos[e.o];
      const key = e.s + "|" + e.o + "|" + e.p;
      if (!a || !b || seen.has(key) || e.s === e.o) continue;
      seen.add(key);
      el("path", { d: this.curve(a, b), class: "gw " + (e.kind === "belief" ? "belief" : e.kind === "reading" ? "reading" : "") }, this.gWalk);
      const lx = (a.x + b.x) / 2 + NW / 2, ly = a.layer === b.layer ? Math.min(a.y, b.y) - 6 - Math.min(40, Math.abs(a.x - b.x) / 12) : (a.y + b.y) / 2 + NH / 2;
      const t = el("text", { x: lx, y: ly, class: "gwl", "text-anchor": "middle" }, this.gWalk);
      t.textContent = e.p.length > 44 ? e.p.slice(0, 43) + "…" : e.p;
    }
  }

  // ---------------------------------------------------------------- pan / zoom
  apply() {
    this.root.setAttribute("transform", `translate(${this.view.x},${this.view.y}) scale(${this.view.k})`);
  }

  fit() {
    const r = this.svg.getBoundingClientRect();
    if (!r.width || !this.size) return;
    const k = Math.min(r.width / this.size.w, r.height / this.size.h, 1.15);
    this.view = { k: Math.max(k, 0.28), x: 6, y: 6 };
    this.apply();
  }

  center(id) {
    const p = this.pos[id], r = this.svg.getBoundingClientRect();
    if (!p) return;
    this.view.x = r.width / 2 - (p.x + NW / 2) * this.view.k;
    this.view.y = r.height / 2 - (p.y + NH / 2) * this.view.k;
    this.apply();
  }

  _pan() {
    let drag = null;
    this.svg.addEventListener("mousedown", ev => { drag = { x: ev.clientX - this.view.x, y: ev.clientY - this.view.y }; });
    window.addEventListener("mousemove", ev => {
      if (!drag) return;
      this.view.x = ev.clientX - drag.x; this.view.y = ev.clientY - drag.y; this.apply();
    });
    window.addEventListener("mouseup", () => { drag = null; });
    this.svg.addEventListener("wheel", ev => {
      ev.preventDefault();
      const r = this.svg.getBoundingClientRect();
      const mx = ev.clientX - r.left, my = ev.clientY - r.top;
      const k = Math.min(3, Math.max(0.2, this.view.k * (ev.deltaY < 0 ? 1.12 : 1 / 1.12)));
      this.view.x = mx - (mx - this.view.x) * (k / this.view.k);
      this.view.y = my - (my - this.view.y) * (k / this.view.k);
      this.view.k = k;
      this.apply();
    }, { passive: false });
    this.svg.addEventListener("dblclick", () => this.fit());
  }
}
