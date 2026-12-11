"""Generation lines of a refinement pass (doc 09 §7.2).

A refinement pass asks what lies behind the leader: which end is wrong
(a manifestation refined), how it came about (a mechanism), or why (a root
cause).  The candidates are reached by a walk over the cause links of the
knowledge graph; three further lines weigh them.  As with every generation
line, these only propose: nothing they read enters the ledger through them.

  cause walk          the leader's dx:CauseLink children, each located by
                      the link's dx:whereRole (a named walk from the leader's
                      location); a child whose own Required effect is missing
                      although its window has closed is pruned
  change correlation  occurrences in the data lake that touch the candidate's
                      element inside the change window before onset; each
                      occurrence type dx:canCause certain modes
  intent vs state     the pattern by which a device reading diverges from the
                      bitemporal intent (an earlier intended value, another
                      trail's value, an arbitrary one), matched with each
                      mode's dx:divergencePattern
  release to defect   the release READ from the element, to the known
                      defects documented against it that show as a candidate
"""

from __future__ import annotations

import math
from typing import Any

WALK_RESIDUAL = 0.10
CHANGE_RESIDUAL = 0.15
INTENT_RESIDUAL = 0.25
DEFECT_RESIDUAL = 0.30
EXPOSURE_RESIDUAL = 0.60          # a defect that could only lie further down: exposure, not occurrence
FLOOR = 0.01


def _abstain(line: str, reason: str, **detail) -> dict:
    return {"line": line, "status": "abstain", "dist": {}, "residual": 1.0, "hyps": {}, "pruned": [],
            "detail": dict(detail, reason=reason)}


def cause_walk(sem, evaluator, ctx: dict, parent: dict) -> dict[str, Any]:
    links = sem.cause_links(parent["mode"])
    if not links:
        return _abstain("cause_walk", "the leader has no documented cause")
    # `about` is the resource whose state the chain explains: the location of the deepest manifestation
    about = parent["location"] if sem.mode(parent["mode"])["grade"] == "Manifestation" else \
        (parent.get("about") or parent["location"])
    lineage = [{"hid": parent["id"], "mode": parent["mode"], "location": parent["location"], "about": parent.get("about")}] \
        + list(parent.get("lineage", []))
    kept, pruned, edges = [], [], []
    for l in links:
        for loc in sem.role_walk(l["role"], parent["location"]):
            m = sem.mode(l["cause"])
            key = f"{l['cause']}@{loc}"
            path = [{"s": f"kb:{parent['mode']}", "p": "dx:causedBy" if l["kind"] == "causes" else "dx:refinedBy",
                     "o": f"kb:{l['cause']}", "via": f"kb:{l['id']}"},
                    {"s": parent["location"], "p": f"kb:{l['role']}", "o": loc}]
            edges += path
            if m["applies_to"] not in sem.classes_of(loc):
                pruned.append({"key": key, "reason": f"{l['cause']} is not documented for {loc}"})
                continue
            if m["effects"]:
                ev = evaluator.evaluate("Hx", l["cause"], loc, ctx)
                miss = [s for s in ev["states"].values() if s["strength"] == "Required" and s["layer"] != "PPE"
                        and s["state"] in ("MISSING", "CONTRADICTED")]
                if miss:
                    pruned.append({"key": key, "reason": f"quiet instrument: {miss[0]['condition']} @ {miss[0]['resource']}"})
                    continue
            kept.append((key, l, loc, path))
    if not kept:
        return dict(_abstain("cause_walk", "every documented cause is ruled out by quiet instruments"), pruned=pruned)
    z = sum(l["share"] for _, l, _, _ in kept) or 1.0
    dist = {key: (1 - WALK_RESIDUAL) * l["share"] / z for key, l, _, _ in kept}
    hyps = {key: {"mode": l["cause"], "location": loc, "about": about, "lineage": lineage, "parent": parent["id"],
                  "link": l["id"], "link_kind": l["kind"],
                  "provenance": {"cause_walk": {"link": l["id"], "where": l["role"], "share": l["share"], "path": path}}}
            for key, l, loc, path in kept}
    return {"line": "cause_walk", "status": "ok", "dist": dist, "residual": WALK_RESIDUAL, "hyps": hyps, "pruned": pruned,
            "detail": {"links": [l["id"] for _, l, _, _ in kept], "walk": edges}}


def _supports(sem, cause_mode: str, child_mode: str) -> bool:
    return cause_mode == child_mode or cause_mode in sem.descendants_of_mode(child_mode)


def change_correlation(sem, children: dict[str, dict], context: list[dict], onset_s: float) -> dict[str, Any]:
    votes: dict[str, float] = {}
    used = []
    for occ in context:
        et = sem.event_types().get(occ["type"])
        if not et or not et["can_cause"] or occ["t_s"] > onset_s + 1.0:
            continue
        w = math.exp(-max(0.0, onset_s - occ["t_s"]) / 900.0)
        for key, h in children.items():
            ne = (sem.role_walk("NE_OF", h["location"]) or [None])[0]
            if ne != occ["entity"]:
                continue
            hit = [m for m in et["can_cause"] if _supports(sem, m, h["mode"])]
            if hit:
                votes[key] = votes.get(key, 0.0) + w
                used.append({"occurrence": occ["occ_id"], "type": occ["type"], "at": occ["entity"], "t_s": occ["t_s"],
                             "supports": key, "through": hit[0]})
    if not votes:
        return _abstain("change_correlation", "no occurrence in the change window touches a candidate's element")
    z = sum(votes.values())
    return {"line": "change_correlation", "status": "ok", "residual": CHANGE_RESIDUAL, "hyps": {}, "pruned": [],
            "dist": {k: (1 - CHANGE_RESIDUAL) * v / z for k, v in votes.items()},
            "detail": {"used": used, "walk": [{"s": f"kb:{sem.event_types()[u['type']]['node']}", "p": "dx:canCause",
                                               "o": f"kb:{u['through']}"} for u in used]}}


def intent_state(sem, children: dict[str, dict], acq_obs: list[dict]) -> dict[str, Any]:
    patterns = [(o["target"], o["answer"]["attrs"]["pattern"]) for o in acq_obs
                if o["answer"].get("attrs", {}).get("pattern")]
    if not patterns:
        return _abstain("intent_state", "no device reading to compare with the intent yet")
    pat = "earlier-intent" if any(p == "earlier-intent" for _, p in patterns) else patterns[-1][1]

    def leaves(mode: str) -> set[str]:
        return {mode} | sem.descendants_of_mode(mode)

    exact = [k for k, h in children.items() if any(sem.mode(m)["divergence"] == pat for m in leaves(h["mode"]))]
    loose = [k for k, h in children.items() if k not in exact
             and any(sem.mode(m)["divergence"] == "arbitrary" for m in leaves(h["mode"]))]
    if not exact and not loose:
        return _abstain("intent_state", f"no candidate leaves the divergence pattern '{pat}'", pattern=pat)
    dist: dict[str, float] = {}
    mass = 1 - INTENT_RESIDUAL
    share_exact = (mass * 0.75 if loose else mass) if exact else 0.0
    for k in exact:
        dist[k] = share_exact / len(exact)
    for k in loose:
        dist[k] = (mass - share_exact) / len(loose)
    return {"line": "intent_state", "status": "ok", "dist": dist, "residual": INTENT_RESIDUAL, "hyps": {}, "pruned": [],
            "detail": {"pattern": pat, "readings": [t for t, _ in patterns], "exact": exact, "also_possible": loose}}


def release_defect(sem, children: dict[str, dict], releases: dict[str, str]) -> dict[str, Any]:
    direct: dict[str, list[str]] = {}
    exposure: dict[str, list[str]] = {}
    walk = []
    for key, h in children.items():
        ne = (sem.role_walk("NE_OF", h["location"]) or [None])[0]
        rel = releases.get(ne)
        if not rel:
            continue
        for d in sem.known_defects():
            if rel not in d["affects"]:
                continue
            for m in d["shows_as"]:
                if m == h["mode"]:
                    direct.setdefault(key, []).append(d["id"])
                elif m in sem.descendants_of_mode(h["mode"]):
                    exposure.setdefault(key, []).append(d["id"])
                else:
                    continue
                walk += [{"s": ne, "p": "reads release", "o": f"kb:REL_{rel}"},
                         {"s": f"kb:{d['node']}", "p": "dx:affectsRelease", "o": f"kb:REL_{rel}"},
                         {"s": f"kb:{d['node']}", "p": "dx:showsAs", "o": f"kb:{m}"}]
    hit, residual = (direct, DEFECT_RESIDUAL) if direct else (exposure, EXPOSURE_RESIDUAL)
    if not hit:
        return _abstain("release_defect", "no known defect of a release read from these elements shows as a candidate",
                        releases=releases)
    return {"line": "release_defect", "status": "ok", "residual": residual, "hyps": {}, "pruned": [],
            "dist": {k: (1 - residual) / len(hit) for k in hit},
            "detail": {"defects": hit, "kind": "documented defect" if direct else "exposure further down",
                       "releases": releases, "walk": walk}}


def pool(results: dict[str, dict], weights: dict[str, float], *, complete: bool) -> dict[str, Any]:
    """Mix the lines over the cause walk's candidates.  If the leader's causes are declared
    complete, they share all of its mass; otherwise the pooled residual stays on the leader
    as 'cause not documented'."""
    keys = sorted(results["cause_walk"]["dist"]) if results["cause_walk"]["status"] == "ok" else []
    active = {l: r for l, r in results.items() if r["status"] == "ok"}
    wsum = sum(weights.get(l, 1.0) for l in active)
    if not keys or wsum <= 0:
        return {"split": {}, "residual": 1.0, "lines": {}, "abstained": sorted(results)}
    split = {k: 0.0 for k in keys}
    residual = 0.0
    lines: dict[str, dict] = {k: {} for k in keys}
    for l, r in active.items():
        w = weights.get(l, 1.0) / wsum
        residual += w * r["residual"]
        for k, p in r["dist"].items():
            if k in split:
                split[k] += w * p
                lines[k][l] = round(p, 6)
            else:
                residual += w * p
    split = {k: (1 - FLOOR) * v + FLOOR / len(keys) for k, v in split.items()}
    if complete:
        z = sum(split.values())
        split, residual = {k: v / z for k, v in split.items()}, 0.0
    else:
        residual = max(0.0, 1.0 - sum(split.values()))
    return {"split": split, "residual": residual, "lines": lines,
            "weights": {l: weights.get(l, 1.0) / wsum for l in active}, "abstained": sorted(l for l in results if l not in active)}
