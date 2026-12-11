"""The diagnosis procedure as a sequence of steps (doc 10 §2).

The stored diagnosis tree is the record of what the agent did.  This module
reads it back as the steps an operator would follow, and for each step works
out the part of the knowledge graph that step walked: which resources, which
documentation, which occurrences.  The GUI plays the steps and highlights
the walk on the three-layer graph.
"""

from __future__ import annotations

import re
from typing import Any

from .kg_view import LAYERS, KGView

STEP_ICON = {"frame": "▣", "generate": "✚", "winnow": "⚖", "refine": "↻", "check": "🔍", "commit": "◆",
             "decision": "◇", "verify": "✓"}


def _num(n: dict) -> int:
    return int(n["id"][1:])


def _hyp_of(label: str) -> tuple[str, str, str] | None:
    m = re.match(r"^(H\d+)(°?)\s+([A-Z0-9_]+)@(\S+?)(?:,|\s|$)", label)
    return (m.group(1), m.group(3), m.group(4)) if m else None


class StepBuilder:
    def __init__(self, sem, tree: list[dict], view: dict, notifications: list[dict]):
        self.sem = sem
        self.kg = KGView(sem)
        self.tree = sorted(tree, key=_num)
        self.view = view or {}
        self.notes = notifications or []
        self.hyps: dict[str, dict] = {}
        self.occ: dict[str, dict] = {}
        self.bindings: list[dict] = []

    # ------------------------------------------------------------------ occurrences (outside the map)
    def _occ(self, oid: str, label: str, kind: str, entity: str | None, types: list[str], title: str = "",
             unresolved: bool = False) -> str:
        nid = f"occ:{oid}"
        if nid not in self.occ:
            self.occ[nid] = {"id": nid, "label": label, "layer": 3, "category": kind, "title": title,
                             "unresolved": unresolved}
            if entity:
                self.bindings.append({"s": nid, "p": "bound to", "o": entity, "kind": "binding"})
            for t in types:
                self.bindings.append({"s": nid, "p": "typed by", "o": t, "kind": "binding"})
            kn = self.sem.occurrence_kinds().get(kind)
            if kn:
                self.bindings.append({"s": nid, "p": "of kind", "o": f"kb:{kn['node']}", "kind": "binding"})
        return nid

    def _type_node(self, kind: str, type_id: str) -> list[str]:
        if kind == "alarm":
            at = self.sem.alarm_types().get(type_id)
            return [self.kg.node_id(at["iri"])] if at and at.get("iri") is not None else []
        et = self.sem.event_types().get(type_id)
        if et:
            return [f"kb:{et['node']}"]
        ob = next((o for o in self.sem.observables().values() if o["id"] == type_id), None)
        return [f"kb:{ob['node']}"] if ob else []

    # ------------------------------------------------------------------ focus of each kind of step
    def _frame_focus(self, n: dict) -> dict:
        nodes, edges = set(), []
        for it in (self.view.get("frame") or {}).get("items", []):
            if not it.get("relevant", True):
                continue
            types = [t for name in it["root_names"][:4] for t in self._type_node("alarm", name)]
            oid = self._occ(f"{self.view.get('incident_no')}:{it['id']}",
                            f"{it['id']} · {len(it['events'])} alarm(s)", "alarm", it["resource"], types,
                            title=f"{it['condition']} at {it['resource']}: {', '.join(it['root_names'][:6])}; records "
                                  f"{', '.join(it['events'][:4])}{' …' if len(it['events']) > 4 else ''}")
            nodes |= {oid, it["resource"], *types}
            for t in types:
                cond = self.sem.alarm_types()[self.kg.label(self.kg.iri(t))]["condition"]
                nodes.add(f"optx:{cond}")
                edges.append({"s": t, "p": "optx:indicatesCondition", "o": f"optx:{cond}"})
        for v in (self.view.get("frame") or {}).get("services", []):
            nodes.add(v["service"])
        for c in n["detail"].get("context", []):
            label = (c["attrs"].get("user") or c["attrs"].get("job") or c["type"])
            oid = self._occ(c["occ_id"], f"{c['type'].lower()} {label}", "session" if c["type"] == "SESSION" else "controller-job",
                            c["entity"], self._type_node("log", c["type"]),
                            title=f"{c['type']} on {c['entity']} at {c['t_s']:+.0f} s: {c['attrs']}")
            nodes |= {oid, c["entity"]}
        return {"nodes": nodes, "edges": edges}

    def _hyp_focus(self, hids: list[str]) -> dict:
        nodes, edges = set(), []
        for hid in hids:
            h = self.hyps.get(hid)
            if not h:
                continue
            nodes |= {h["location"], f"kb:{h['mode']}"}
            edges.append({"s": f"kb:{h['mode']}", "p": "hypothesis at", "o": h["location"], "kind": "belief"})
        return {"nodes": nodes, "edges": edges}

    @staticmethod
    def _edges_focus(edges: list[dict]) -> dict:
        nodes = set()
        out = []
        for e in edges or []:
            nodes |= {e["s"], e["o"]}
            if e.get("via"):
                nodes.add(e["via"])
            out.append({"s": e["s"], "p": e["p"], "o": e["o"], "kind": "walk"})
        return {"nodes": nodes, "edges": out}

    def _check_focus(self, n: dict) -> dict:
        d = n["detail"]
        f = self._edges_focus(d.get("walk"))
        cid = f"kb:{d['check_id']}"
        f["nodes"] |= {cid}
        if self.kg.exists(d.get("target", "")):
            f["nodes"].add(d["target"])
            f["edges"].append({"s": cid, "p": "run on", "o": d["target"], "kind": "walk"})
        for hid, ans in (d.get("expects") or {}).items():
            h = self.hyps.get(hid)
            if h and any(e["check"] == d["check_id"] for e in self.sem.mode(h["mode"])["expects"]):
                f["nodes"].add(f"kb:{h['mode']}")
                f["edges"].append({"s": f"kb:{h['mode']}", "p": f"dx:expects “{ans}”", "o": cid, "kind": "walk"})
        acq = d.get("acq") or {}
        for s in acq.get("steps", []):
            if s.get("step_node"):
                f["nodes"].add(s["step_node"])
            if self.kg.exists(s.get("ne", "")):
                f["nodes"].add(s["ne"])
            rel = (s.get("fields") or {}).get("release")
            if rel and self.kg.exists(f"kb:REL_{rel}"):
                f["nodes"].add(f"kb:REL_{rel}")
                f["edges"].append({"s": s["ne"], "p": "reads release", "o": f"kb:REL_{rel}", "kind": "reading"})
        for o in acq.get("occurrences", []):
            reading = o["occ_kind"] == "device-reading"
            label = (f"reading: {acq['answer']['class']}" if reading else
                     f"{o['type']} {o['t_event'][11:19] if not o['occ_id'].startswith('chg') else o['occ_id']}")
            oid = self._occ(o["occ_id"], label, o["occ_kind"], o["entity"] if o.get("resolved", True) else None,
                            self._type_node(o["occ_kind"], o["type"]),
                            title=f"{o['occ_id']} · {o['occ_kind']} · {o['type']} · {o['t_event']}",
                            unresolved=not o.get("resolved", True))
            f["nodes"] |= {oid, o["entity"]}
        return f

    # ------------------------------------------------------------------ steps
    def build(self) -> dict[str, Any]:
        steps: list[dict] = []
        by_id = {n["id"]: n for n in self.tree}
        post: dict[str, float] = {}
        check_step: dict[str, dict] = {}

        def new(kind: str, title: str, n: dict, **extra) -> dict:
            s = {"idx": len(steps), "kind": kind, "icon": STEP_ICON.get(kind, "•"), "title": title, "t": n["t_agent"],
                 "cycle": n["cycle"], "nodes": [n["id"]], "posterior": dict(post), "focus": {"nodes": set(), "edges": []},
                 "detail": {}, **extra}
            steps.append(s)
            return s

        def merge(s: dict, f: dict) -> None:
            s["focus"]["nodes"] |= set(f["nodes"])
            s["focus"]["edges"] += f["edges"]

        for n in self.tree:
            k, d = n["kind"], n["detail"]
            last = steps[-1] if steps else None
            if k == "root":
                continue
            if k == "frame":
                s = new("frame", "Frame the case", n)
                s["detail"] = {"onset": d.get("onset"), "items": d.get("items"), "services": d.get("services"),
                               "quiet": len(d.get("quiet") or []), "context": d.get("context", [])}
                merge(s, self._frame_focus(n))
            elif k == "generate":
                refine = str(d.get("pass", "")).startswith("refine")
                if not (last and last["kind"] == ("refine" if refine else "generate")):
                    last = new("generate", "Generate hypotheses", n)
                else:
                    last["nodes"].append(n["id"])
                last["detail"].setdefault("lines", []).append(
                    {"line": d.get("line"), "status": d.get("status"), "dist": d.get("dist"), "residual": d.get("residual"),
                     "reason": (d.get("detail") or {}).get("reason"), "info": {k2: v for k2, v in (d.get("detail") or {}).items()
                                                                              if k2 in ("used", "pattern", "defects", "kind", "releases", "rationale")}})
                merge(last, self._edges_focus(d.get("walk")))
            elif k in ("pruned", "analogy") and last:
                last["nodes"].append(n["id"])
                if k == "pruned":
                    last["detail"].setdefault("pruned", []).append({"key": d.get("key"), "reason": d.get("reason")})
            elif k == "hypothesis" and last:
                last["nodes"].append(n["id"])
                h = _hyp_of(n["label"])
                if h and "residual_of" not in d:
                    self.hyps[h[0]] = {"id": h[0], "mode": h[1], "location": h[2], "grade": d.get("grade")}
                    last["detail"].setdefault("hypotheses", []).append(
                        {"id": h[0], "mode": h[1], "location": h[2], "mass": n.get("mass"), "lines": d.get("lines"),
                         "label": self.sem.mode(h[1])["label"] if h[1] in self.sem.all_modes() else h[1]})
                    merge(last, self._hyp_focus([h[0]]))
                    merge(last, self._edges_focus(d.get("walk")))
                elif "residual_of" in d:
                    last["detail"].setdefault("hypotheses", []).append(
                        {"id": d["residual_of"] + "°", "mode": "cause not documented", "location": "", "mass": n.get("mass"),
                         "label": d.get("note", "")})
            elif k == "evaluate":
                s = new("winnow", f"Winnow (cycle {n['cycle']})", n)
                s["detail"] = {"counts": d.get("counts"), "questions": []}
            elif k == "question" and last:
                tgt = last if last["kind"] == "winnow" else steps[-1]
                tgt["nodes"].append(n["id"])
                tgt["detail"].setdefault("questions", []).append({"text": d.get("text"), "answer": d.get("answer"),
                                                                 "eliminates": d.get("eliminates"), "bits": d.get("bits")})
            elif k == "synthesis":
                post = dict(n.get("posterior") or {})
                tgt = next((s for s in reversed(steps) if s["kind"] == "winnow"), None) or new("winnow", "Winnow", n)
                tgt["nodes"].append(n["id"])
                tgt["posterior"] = dict(post)
                tgt["detail"]["terms"] = d.get("terms")
                top = sorted((h for h in post if h != "NOTA"), key=lambda h: -post[h])[:3]
                merge(tgt, self._hyp_focus(top))
            elif k == "decision":
                dec = d.get("decision")
                if dec == "refine":
                    s = new("refine", f"Refine {d.get('refine_no')}: what lies behind {d.get('mode')}?", n)
                    s["detail"] = {"leader": d.get("leader"), "mode": d.get("mode"), "location": d.get("location"),
                                   "grade": d.get("grade"), "split": d.get("split"), "residual": d.get("residual"),
                                   "weights": d.get("weights"), "tests": d.get("tests")}
                    s["focus"]["nodes"] |= {f"kb:{d.get('mode')}", d.get("location")}
                elif dec == "commit":
                    s = new("commit", "Commit", n)
                    s["detail"] = {"tests": d.get("tests"), "leader": d.get("leader"), "fit": d.get("fit")}
                    merge(s, self._hyp_focus([d.get("leader")]))
                else:
                    s = new("decision", {"collapse": "Answer at the grade reached", "idk": "No commitment",
                                         "limit": "Budget limit", "regenerate": "Return pass"}.get(dec, str(dec)), n)
                    s["detail"] = {"decision": dec, "reasons": d.get("reasons")}
            elif k == "check":
                s = new("check", f"Check {d.get('check_id')}({d.get('target')})", n)
                acq = d.get("acq") or {}
                s["detail"] = {"check_id": d.get("check_id"), "target": d.get("target"), "bits": d.get("bits"),
                               "effort_h": d.get("effort_h"), "rate": d.get("rate"), "why": d.get("why"),
                               "orchestrator": d.get("orchestrator"), "ranked": d.get("ranked"), "method": d.get("method"),
                               "observable": d.get("observable"), "target_ne": d.get("target_ne"),
                               "expects": d.get("expects"), "p_answer": d.get("p_answer"), "answers": [],
                               "acq": {"script": acq.get("script"), "answer": acq.get("answer"),
                                       "steps": acq.get("steps"), "occurrences": acq.get("occurrences")} if acq else None}
                merge(s, self._check_focus(n))
                check_step[n["id"]] = s
            elif k == "answer":
                s = check_step.get(n.get("parent"))
                if s:
                    s["nodes"].append(n["id"])
                    s["detail"]["answers"].append({"label": n["label"], "taken": n.get("taken"), "mass": n.get("mass"),
                                                   "answer": d.get("answer"), "next": d.get("next"), "hyps": d.get("hyps")})
            elif k == "verify":
                s = new("verify", "Verify", n)
                s["detail"] = {"label": n["label"], "check_id": d.get("check_id"), "target": d.get("target"),
                               "predicted": d.get("predicted"), "observed": d.get("observed"), "ok": d.get("ok"),
                               "acq": d.get("acq"), "repair": d.get("repair")}
                if d.get("check_id"):
                    merge(s, self._check_focus({"detail": dict(d, expects={})}))

        # every step shows the tree as it stood when the step ended
        for i, s in enumerate(steps):
            upto = max(_num(by_id[x]) for x in s["nodes"])
            nxt = min((_num(by_id[x]) for t in steps[i + 1:] for x in t["nodes"][:1]), default=10 ** 9)
            s["tree_upto"] = max(upto, nxt - 1) if nxt != 10 ** 9 else max(_num(n) for n in self.tree)
            s["title_full"] = by_id[s["nodes"][0]]["label"]
            s["notifications"] = []
        for nt in self.notes:
            payload = nt["payload"].get("extended") or nt["payload"].get("strict") or {}
            body = payload.get("ietf-incident:incident-notification") or {}
            t_iso = nt["event_time"]
            entry = {"seq": nt["seq"], "kind": nt["kind"], "time": t_iso,
                     "causes": [c["cause-name"].split(":")[-1] + " @ " + ", ".join(r["name"] for r in c.get("resource", []))
                                for c in body.get("probable-causes", {}).get("probable-cause", [])],
                     "decision": (body.get("diag-agent-incident-ext:diagnosis-summary") or {}).get("decision")}
            t_s = self._rel(t_iso)
            tgt = next((s for s in reversed(steps) if s["t"] <= t_s + 1e-3), steps[0] if steps else None)
            if tgt is not None:
                tgt["notifications"].append(entry)

        graph = self._graph(steps)
        for s in steps:
            s["focus"] = {"nodes": sorted(x for x in s["focus"]["nodes"] if x), "edges": s["focus"]["edges"]}
        root = next((n for n in self.tree if n["kind"] == "root"), {"label": ""})
        return {"incident": {"no": self.view.get("incident_no"), "name": self.view.get("name"), "title": root["label"],
                             "status": self.view.get("status"), "decision": self.view.get("decision"),
                             "detail": self.view.get("detail"), "resolve_advice": self.view.get("resolve_advice"),
                             "created_at": self.view.get("created_at"), "kb_release": self.view.get("kb_release"),
                             "llm_profile": self.view.get("llm_profile"), "chain": self.view.get("chain"),
                             "leader": self.view.get("leader"), "narration": (root.get("detail") or {}).get("narration"),
                             "repair_scope": self.view.get("repair_scope")},
                "hypotheses": self.hyps, "steps": steps, "tree": self.tree, "graph": graph, "layers": LAYERS}

    def _rel(self, iso: str) -> float:
        from ..environment.substrate.clock import seconds_between
        try:
            return seconds_between(self.view.get("created_at"), iso)
        except Exception:  # noqa: BLE001
            return 0.0

    # ------------------------------------------------------------------ the incident's part of the graph
    def _graph(self, steps: list[dict]) -> dict:
        kg, sem = self.kg, self.sem
        ids: set[str] = set()
        for s in steps:
            ids |= {x for x in s["focus"]["nodes"] if x and not x.startswith("occ:")}
        for b in self.bindings:
            ids.add(b["o"])
        for i in list(ids):                                   # structural context of every resource
            if kg.exists(i) and sem.exists(i):
                ids |= set(kg.hosting(i))
                if sem.kind_of(i) == "port":
                    ids |= set(kg.links_of(i))
                if sem.kind_of(i) == "ne":
                    ep = sem.endpoint(i)
                    if ep:
                        ids.add(ep["node"])
                    t = sem.equipment_type(i)
                    if t:
                        ids.add(f"kb:{t}")
                    mgr = sem.manager_of(i)
                    if mgr:
                        ids.add(mgr)
        modes = {i[3:] for i in ids if i.startswith("kb:") and i[3:] in sem.all_modes()}
        for m in list(modes):                                 # the documentation around every mode in play
            for l in sem.cause_links(m):
                if l["cause"] in modes:
                    ids.add(f"kb:{l['id']}")
            for e in sem.mode(m)["expects"]:
                ids.add(f"kb:{e['check']}")
        for d in sem.known_defects():
            if set(d["shows_as"]) & modes:
                ids.add(f"kb:{d['node']}")
                ids |= {f"kb:REL_{r}" for r in d["affects"] + d["fixed_in"]}
        for i in list(ids):
            if i.startswith("kb:CHK_"):
                chk = sem.checks().get(i[3:])
                if chk and chk.get("observes"):
                    ids.add(f"kb:{chk['observes']}")
                    ob = sem.observables()[chk["observes"]]
                    ids |= {f"kb:{m}" for m in ob["methods"]}
                    kn = sem.occurrence_kinds().get(ob["kind"])
                    if kn:
                        ids.add(f"kb:{kn['node']}")
        g = kg.subgraph(ids)
        have = {n["id"] for n in g["nodes"]}
        g["nodes"] += list(self.occ.values())
        g["edges"] += [b for b in self.bindings if b["o"] in have]
        # cause links are reified: draw them as one qualified edge between the two modes
        link_nodes = {n["id"] for n in g["nodes"] if n["category"] == "CauseLink"}
        for ln in link_nodes:
            l = next(x for m in sem.all_modes() for x in sem.cause_links(m) if f"kb:{x['id']}" == ln)
            if f"kb:{l['effect']}" in have and f"kb:{l['cause']}" in have:
                g["edges"].append({"s": f"kb:{l['effect']}", "o": f"kb:{l['cause']}", "kind": "cause", "via": ln,
                                   "p": ("dx:causedBy" if l["kind"] == "causes" else "dx:refinedBy")
                                        + f" · where {l['role']} · share {l['share']:.2f}"})
        g["nodes"] = [n for n in g["nodes"] if n["id"] not in link_nodes]
        g["edges"] = [e for e in g["edges"] if e["s"] not in link_nodes and e["o"] not in link_nodes]
        return g
