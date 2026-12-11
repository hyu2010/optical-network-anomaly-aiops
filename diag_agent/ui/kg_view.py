"""Knowledge-graph views for the GUI (doc 10 §3).

The semantic memory is one RDF dataset.  The GUI shows it as three layers
plus a fourth band that is deliberately NOT part of the graph:

  layer 0   RFC 9940 terms            onm:
  layer 1   optical domain            optx: schema, the network (g:net), intent (g:intent),
                                      and the vocabularies that type occurrences
  layer 2   diagnosis                 dx: schema and the KB (fault modes, cause links,
                                      checks, observables, methods, defects, rules)
  band X    occurrences               alarms, log events, change records, readings: held in
                                      their stores and bound to layers 1-2 by the application
                                      (Option C).  Drawn with dashed binding edges.

Node ids are stable strings: a YANG id for a resource ("B.OTU.line_to_C"),
a qualified name for schema and KB terms ("kb:OH_TX_WRONG", "optx:Port"),
and the local name for the other nodes of the network graph ("mgmt-B").
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from rdflib import BNode, Literal, URIRef
from rdflib.namespace import OWL, RDF, RDFS

from ..semantic_memory.namespaces import DX, KB, ONM, OPTX

LAYERS = [
    {"id": 0, "key": "onm", "name": "Layer 0 — RFC 9940 terms",
     "note": "Resource, Event, Occurrence, Fault, Cause, Problem, Incident, Symptom, Alarm. No fault knowledge."},
    {"id": 1, "key": "optx", "name": "Layer 1 — Optical domain",
     "note": "Network elements, boards, ports, spans, OTU pipes, services; intent; equipment types and releases; the types of occurrences."},
    {"id": 2, "key": "dx", "name": "Layer 2 — Diagnosis",
     "note": "Fault modes and cause links, effects, checks, observables and acquisition methods, known defects, rules."},
    {"id": 3, "key": "occ", "name": "Occurrences — outside the map (Option C)",
     "note": "Alarms, log events, change records and device readings stay in their stores. The binder ties each to an entity and a type."},
]
NS = (("onm", str(ONM)), ("optx", str(OPTX)), ("dx", str(DX)), ("kb", str(KB)),
      ("rdfs", str(RDFS)), ("rdf", str(RDF)), ("owl", str(OWL)))
L1_TYPES = {"AlarmType", "LogEventType", "OccurrenceKind", "EquipmentType", "SoftwareRelease", "ConfigItem", "Layer",
            "IntentStatement", "ManagementEndpoint"}
SKIP_PRED = {str(DX.dependsOn), str(OPTX.hasHop), str(OPTX.yangId), str(OPTX.yangPath)}


class KGView:
    def __init__(self, sem):
        self.sem = sem
        self.ds = sem.ds
        self._net = str(sem.NET)

    # ------------------------------------------------------------------ ids
    def node_id(self, term: Any) -> str:
        if term in self.sem._yid_of:
            return self.sem._yid_of[term]
        s = str(term)
        for pfx, ns in NS:
            if s.startswith(ns):
                return f"{pfx}:{s[len(ns):]}"
        if s.startswith(self._net):
            return s[len(self._net):]
        return s

    def iri(self, nid: str) -> URIRef:
        if nid in self.sem._iri_of:
            return self.sem._iri_of[nid]
        if ":" in nid and not nid.startswith("http") and not nid.startswith("urn"):
            pfx, loc = nid.split(":", 1)
            for p, ns in NS:
                if p == pfx:
                    return URIRef(ns + loc)
        if nid.startswith("http") or nid.startswith("urn"):
            return URIRef(nid)
        return URIRef(self._net + nid)

    def exists(self, nid: str) -> bool:
        n = self.iri(nid)
        return (n, None, None) in self.ds or (None, None, n) in self.ds

    # ------------------------------------------------------------------ classification
    def types(self, node: URIRef) -> list[str]:
        return sorted(self.node_id(t) for t in self.ds.objects(node, RDF.type) if isinstance(t, URIRef))

    def category(self, node: URIRef) -> str:
        ts = [t for t in self.types(node) if not t.startswith("owl:")]
        if not ts:
            if (node, RDF.type, OWL.Class) in self.ds:
                return "class"
            return "property" if any(t.startswith("owl:") for t in self.types(node)) else "node"
        # the most specific type: one that is not a superclass of another
        ts.sort(key=lambda t: -len(self.sem._supers.get(self.iri(t), ())))
        return ts[0].split(":", 1)[1]

    def layer(self, node: URIRef) -> int:
        s = str(node)
        if s.startswith(str(ONM)):
            return 0
        if s.startswith(str(OPTX)) or s.startswith(self._net):
            return 1
        if s.startswith(str(DX)):
            return 2
        if s.startswith(str(KB)):
            cat = self.category(node)
            sup = {self.node_id(c).split(":", 1)[-1] for t in self.ds.objects(node, RDF.type)
                   for c in self.sem._supers.get(t, {t})}
            if cat in L1_TYPES or sup & {"Condition", "Resource"}:
                return 1
            return 2
        return 1

    def label(self, node: URIRef) -> str:
        for p in (RDFS.label, OPTX.alarmName, DX.checkId, DX.methodId, DX.defectId, OPTX.eventTypeId, DX.obsId,
                  OPTX.releaseId, OPTX.typeName, OPTX.kindKey, DX.ruleId, DX.termId, OPTX.itemKey, DX.stepId):
            v = self.ds.value(node, p)
            if v is not None and p != RDFS.label:
                return str(v)
        nid = self.node_id(node)
        return nid.split(":", 1)[1] if nid.split(":", 1)[0] in ("kb", "optx", "onm", "dx") and ":" in nid else nid

    def brief(self, nid: str) -> dict:
        n = self.iri(nid)
        long = self.ds.value(n, RDFS.label)
        layer, cat = self.layer(n), self.category(n)
        if cat == "class":
            sup = {self.node_id(c) for c in self.sem._supers.get(n, ())}
            cat = "term" if layer == 0 else ("Condition" if "onm:Condition" in sup else "class")
        return {"id": nid, "label": self.label(n), "layer": layer, "category": cat,
                "title": str(long) if long is not None else ""}

    # ------------------------------------------------------------------ one node, with neighbours
    def describe(self, nid: str, limit: int = 80) -> dict:
        n = self.iri(nid)
        out = self.brief(nid)
        out["types"] = self.types(n)
        props, edges = [], []
        for p, o in sorted(self.ds.predicate_objects(n), key=lambda x: (str(x[0]), str(x[1]))):
            if str(p) in SKIP_PRED or p == RDF.type:
                continue
            if isinstance(o, Literal):
                props.append({"p": self.node_id(p), "v": str(o)[:600]})
            elif isinstance(o, BNode):
                inner = {self.node_id(pp): (self.node_id(oo) if isinstance(oo, URIRef) else str(oo)[:200])
                         for pp, oo in self.ds.predicate_objects(o) if pp != RDF.type}
                props.append({"p": self.node_id(p), "v": inner})
            else:
                edges.append({"s": nid, "p": self.node_id(p), "o": self.node_id(o), "dir": "out"})
        for s, p in sorted(self.ds.subject_predicates(n), key=lambda x: (str(x[1]), str(x[0]))):
            if str(p) in SKIP_PRED or isinstance(s, BNode):
                continue
            edges.append({"s": self.node_id(s), "p": self.node_id(p), "o": nid, "dir": "in"})
        out["props"] = props
        out["edges"] = edges[:limit]
        out["more_edges"] = max(0, len(edges) - limit)
        graphs = sorted({str(g.identifier).rsplit("/graph/", 1)[-1] for g in self.ds.contexts((n, None, None))
                         if "/graph/" in str(g.identifier)})
        out["named_graphs"] = graphs
        return out

    # ------------------------------------------------------------------ schema: the three layers
    def schema(self) -> dict:
        onto = self.ds.graph(URIRef("https://optical-aiops.example/graph/ontology"))
        nodes: dict[str, dict] = {}
        edges = []

        def add(c) -> str | None:
            if not isinstance(c, URIRef) or str(c).startswith(str(OWL)) or str(c).startswith("http://www.w3.org/ns/prov"):
                return None
            nid = self.node_id(c)
            if nid not in nodes:
                comment = onto.value(c, RDFS.comment) or onto.value(c, URIRef("http://www.w3.org/2004/02/skos/core#definition"))
                nodes[nid] = {"id": nid, "label": nid.split(":", 1)[1], "layer": self.layer(c), "category": "class",
                              "title": str(comment)[:400] if comment is not None else ""}
            return nid

        for c in onto.subjects(RDF.type, OWL.Class):
            add(c)
        for s, _, o in onto.triples((None, RDFS.subClassOf, None)):
            a, b = add(s), add(o)
            if a and b:
                edges.append({"s": a, "p": "rdfs:subClassOf", "o": b, "kind": "subclass"})
        for s, _, o in onto.triples((None, DX.kindOf, None)):
            a, b = add(s), add(o)
            if a and b:
                edges.append({"s": a, "p": "dx:kindOf", "o": b, "kind": "kindof"})
        for p in onto.subjects(RDF.type, OWL.ObjectProperty):
            d, r = onto.value(p, RDFS.domain), onto.value(p, RDFS.range)
            a, b = (add(d) if d is not None else None), (add(r) if r is not None else None)
            if a and b and a != b:
                edges.append({"s": a, "p": self.node_id(p), "o": b, "kind": "property"})
        # group the classes of layers 1-2 by the RFC 9940 term they specialise, or hold the kinds of
        up: dict[str, list[str]] = defaultdict(list)
        kind_of: dict[str, str] = {}
        for e in edges:
            if e["kind"] == "subclass":
                up[e["s"]].append(e["o"])
            elif e["kind"] == "kindof":
                kind_of[e["s"]] = e["o"]

        def term_of(nid: str, seen: tuple = ()) -> str | None:
            if nid.startswith("onm:"):
                return nid[4:]
            if nid in kind_of:
                return "kinds of " + kind_of[nid][4:]
            for u in up.get(nid, []):
                if u not in seen:
                    t = term_of(u, seen + (nid,))
                    if t:
                        return t
            return None

        for nid, n in nodes.items():
            n["category"] = "term" if n["layer"] == 0 else (term_of(nid) or "other")
        counts: dict[str, int] = defaultdict(int)
        for s, _, o in self.ds.triples((None, RDF.type, None)):
            if isinstance(o, URIRef):
                counts[self.node_id(o)] += 1
        for nid, n in nodes.items():
            n["instances"] = counts.get(nid, 0)
        return {"layers": LAYERS[:3], "nodes": sorted(nodes.values(), key=lambda n: (n["layer"], n["id"])), "edges": edges,
                "named_graphs": self.sem.graphs(), "occurrence_kinds": list(self.sem.occurrence_kinds().values())}

    # ------------------------------------------------------------------ a subgraph around a set of nodes
    def subgraph(self, ids: set[str]) -> dict:
        """Nodes `ids` plus every triple between two of them, and the RFC 9940 term each maps to."""
        ids = {i for i in ids if i and self.exists(i)}
        iri = {i: self.iri(i) for i in ids}
        rev = {v: k for k, v in iri.items()}
        nodes = {i: self.brief(i) for i in ids}
        edges, seen = [], set()
        for i, n in iri.items():
            for p, o in self.ds.predicate_objects(n):
                if o in rev and str(p) not in SKIP_PRED and p != RDF.type and rev[o] != i:
                    key = (i, self.node_id(p), rev[o])
                    if key not in seen:
                        seen.add(key)
                        edges.append({"s": i, "p": key[1], "o": rev[o]})
                elif isinstance(o, BNode):            # reified qualifiers (hops, expectations): follow one level
                    for pp, oo in self.ds.predicate_objects(o):
                        if oo in rev and rev[oo] != i:
                            key = (i, f"{self.node_id(p)} / {self.node_id(pp)}", rev[oo])
                            if key not in seen:
                                seen.add(key)
                                edges.append({"s": i, "p": key[1], "o": rev[oo]})
        # layer 0: the RFC 9940 term behind each node (through its class: subClassOf, or kindOf)
        for i, n in list(iri.items()):
            for t in self.ds.objects(n, RDF.type):
                for c in self.sem._supers.get(t, {t}):
                    term, how = None, None
                    if str(c).startswith(str(ONM)):
                        term, how = c, "is a"
                    else:
                        k = self.ds.value(c, DX.kindOf)
                        if k is not None:
                            term, how = k, "kind of"
                    if term is None:
                        continue
                    tid = self.node_id(term)
                    if tid not in nodes:
                        nodes[tid] = self.brief(tid)
                    key = (i, how, tid)
                    if key not in seen:
                        seen.add(key)
                        edges.append({"s": i, "p": how, "o": tid, "kind": "term"})
                    break
        terms = {i for i, n in nodes.items() if n["layer"] == 0}
        onto = self.ds
        for a in terms:
            for p, o in onto.predicate_objects(self.iri(a)):
                b = self.node_id(o)
                if b in terms and b != a and p == RDFS.subClassOf:
                    edges.append({"s": a, "p": "rdfs:subClassOf", "o": b, "kind": "subclass"})
        for p in self.ds.subjects(RDF.type, OWL.ObjectProperty):
            if not str(p).startswith(str(ONM)):
                continue
            d, r = self.ds.value(p, RDFS.domain), self.ds.value(p, RDFS.range)
            if d is not None and r is not None:
                a, b = self.node_id(d), self.node_id(r)
                if a in terms and b in terms and a != b:
                    edges.append({"s": a, "p": self.node_id(p), "o": b, "kind": "term-relation"})
        return {"nodes": list(nodes.values()), "edges": edges}

    def hosting(self, nid: str) -> list[str]:
        """Board and network element above a port or board (for context in the picture)."""
        out, cur = [], self.iri(nid)
        for _ in range(3):
            up = next((o for o in self.ds.objects(cur, ONM.partOf)), None)
            if up is None:
                break
            out.append(self.node_id(up))
            cur = up
        return out

    def links_of(self, nid: str) -> list[str]:
        n = self.iri(nid)
        return sorted({self.node_id(s) for p in (OPTX.txPort, OPTX.rxPort) for s in self.ds.subjects(p, n)})
