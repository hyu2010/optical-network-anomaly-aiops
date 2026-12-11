"""Management-plane facts, configuration intent and method steps -> RDF (doc 09 §4).

Three lifecycle writers use this module:
  Onboarding     per NE: equipment type, management endpoint, control board,
                 and the software release the inventory CLAIMS
  Provisioning   data/yang/intent.json -> optx:IntentStatement, one per
                 resource, item and validity interval (earlier ones are kept)
  Documentation  branching method scripts -> dx:MethodStep / dx:Outcome, so
                 that a walk can pass through the steps.  The script file
                 stays the single source of truth.
"""

from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import quote

import yaml
from rdflib import BNode, Graph, Literal, URIRef
from rdflib.namespace import RDF, RDFS, XSD

from ..namespaces import DX, KB, ONM, OPTX, net_ns

CONTROLLER = "ctrl-01"


def release_iri(release_id: str) -> URIRef:
    return KB["REL_" + "".join(c if c.isalnum() else "_" for c in release_id)]


def mgmt_graph(yang_dir: Path, tid: str, ne_ids: list[str]) -> Graph:
    NET = net_ns(tid)
    g = Graph()
    claimed: dict[str, str] = {}
    inv = json.loads((Path(yang_dir) / "inventory.json").read_text())
    for ne in inv["ietf-network-hardware-inventory:network-hardware-inventory"]["network-elements"]["network-element"]:
        for c in ne.get("components", {}).get("component", []):
            if c.get("software-rev") and c.get("class", "").endswith("chassis"):
                claimed[ne["uuid"]] = c["software-rev"]
    ctrl = NET[CONTROLLER]
    g.add((ctrl, RDF.type, OPTX.ManagementSystem))
    g.add((ctrl, OPTX.yangId, Literal(CONTROLLER)))
    g.add((ctrl, OPTX.hasType, KB.ET_CONTROLLER))
    g.add((ctrl, OPTX.runsRelease, KB.REL_CTRL_4_2))
    ep = NET["mgmt-" + CONTROLLER]
    g.add((ctrl, OPTX.reachableVia, ep))
    g.add((ep, RDF.type, OPTX.ManagementEndpoint))
    g.add((ep, OPTX.mgmtProtocol, Literal("https")))
    g.add((ep, OPTX.mgmtAddress, Literal("ctrl-01.lab.example:8443")))
    g.add((ep, OPTX.credentialsRef, Literal("vault:controller-readonly")))
    for ne in sorted(ne_ids):
        n = NET[quote(ne, safe="._-~")]
        g.add((n, OPTX.hasType, KB.ET_OSN9800))
        g.add((ctrl, OPTX.manages, n))
        g.add((n, OPTX.controlBoard, NET[quote(f"{ne}.SCC", safe="._-~")]))
        ep = NET[f"mgmt-{ne}"]
        g.add((n, OPTX.reachableVia, ep))
        g.add((ep, RDF.type, OPTX.ManagementEndpoint))
        g.add((ep, OPTX.mgmtProtocol, Literal("ssh")))
        g.add((ep, OPTX.mgmtAddress, Literal(f"ne-{ne.lower()}.lab.example:22")))
        g.add((ep, OPTX.credentialsRef, Literal("vault:ne-readonly")))
        if ne in claimed:
            g.add((n, OPTX.runsRelease, release_iri(claimed[ne])))
    return g


def intent_graph(yang_dir: Path, tid: str) -> Graph:
    NET = net_ns(tid)
    g = Graph()
    path = Path(yang_dir) / "intent.json"
    if not path.exists():
        return g
    for s in json.loads(path.read_text())["diag-agent-intent:intent"]["statement"]:
        n = NET[f"intent/{s['id']}"]
        item = KB["CI_" + s["item"].replace("-", "_").replace(".", "_")]
        g.add((item, RDF.type, OPTX.ConfigItem))
        g.add((item, OPTX.itemKey, Literal(s["item"])))
        g.add((n, RDF.type, OPTX.IntentStatement))
        g.add((n, OPTX.aboutResource, NET[quote(s["resource"], safe="._-~")]))
        g.add((n, OPTX.configItem, item))
        g.add((n, OPTX.intendedValue, Literal(s["value"])))
        g.add((n, OPTX.setBy, Literal(s["origin"])))
        g.add((n, OPTX.intentFrom, Literal(s["valid-from"], datatype=XSD.dateTime)))
        if s.get("valid-to"):
            g.add((n, OPTX.intentTo, Literal(s["valid-to"], datatype=XSD.dateTime)))
    return g


def _when_text(when) -> str:
    if not when:
        return "otherwise"
    return " and ".join(f"{a} {op} {b}" for a, op, b in when)


def method_step_graph(kb: Graph, scripts_root: Path) -> Graph:
    """Steps of branching methods as entities (rule E1), generated from the script."""
    g = Graph()
    for m in kb.subjects(RDF.type, DX.AcquisitionMethod):
        ref = kb.value(m, DX.script)
        path = Path(scripts_root) / str(ref) if ref else None
        if path is None or not path.exists():
            continue
        doc = yaml.safe_load(path.read_text()) or {}
        steps = doc.get("steps")
        if not isinstance(steps, dict):          # linear script: the steps stay an attribute of the method
            continue
        mid = str(kb.value(m, DX.methodId)).replace("-", "_")
        node = {sid: KB[f"{mid}_{sid}"] for sid in steps}
        for sid, st in steps.items():
            sn = node[sid]
            g.add((m, DX.hasStep, sn))
            g.add((sn, RDF.type, DX.MethodStep))
            g.add((sn, DX.stepId, Literal(sid)))
            run = st.get("run")
            g.add((sn, DX.runsCommand, Literal("; ".join(run) if isinstance(run, list) else str(run))))
            g.add((sn, RDFS.label, Literal(f"{doc.get('id', mid)} {sid}")))
            for br in st.get("branches", []):
                o = BNode()
                g.add((sn, DX.onOutcome, o))
                g.add((o, RDF.type, DX.Outcome))
                g.add((o, DX.outcomeWhen, Literal(_when_text(br.get("when")))))
                if br.get("next"):
                    g.add((o, DX.nextStep, node[br["next"]]))
                if br.get("answer"):
                    g.add((o, DX.givesAnswer, Literal(br["answer"])))
        if doc.get("start") in node:
            g.add((m, DX.startsAt, node[doc["start"]]))
    return g


def probable_cause_graph(kb: Graph) -> Graph:
    """Reify every alarm-type -> fault-mode probable cause (rules P1, P2)."""
    g = Graph()
    for at, _, mode in kb.triples((None, DX.possibleCause, None)):
        n = KB[f"PC_{str(at).rsplit('#', 1)[-1]}__{str(mode).rsplit('#', 1)[-1]}"]
        g.add((n, RDF.type, DX.ProbableCause))
        g.add((n, DX.ofAlarmType, at))
        g.add((n, DX.namesMode, mode))
    _ = ONM
    return g
