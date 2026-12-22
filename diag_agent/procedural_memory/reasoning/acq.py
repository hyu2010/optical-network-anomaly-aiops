"""Winnowing on acquired evidence (doc 09 §7.3-§7.4).

A fault mode's `dx:Expectation`s say what a check would answer if the mode
were the cause.  They are the "predicted universe of evidence" for evidence
that is not in the data lake and has to be fetched.  This module resolves
them for a hypothesis and turns each answer into a ledger term:

  T_check  a state read (overhead, backup health)
             -8 for a hypothesis whose predicted class differs; 0 otherwise,
             and 0 where it predicts nothing.  NOTA neutral.  If the answer is
             a `dx:conclusive` expectation of some hypothesis (it observes the
             cause itself, not a consequence), "cause not documented" gets -8.
  T_occ    a typed occurrence searched for over a window (change record,
           restart event, controller edit)
             found      requires it: 0 · predicts another class: -8 ·
                        does not predict it: ln(rate x window), the chance of
                        a coincidence, clipped at -8.  NOTA charged -2, or
                        the same coincidence if the event is a
                        `dx:conclusive` expectation of some hypothesis.
             not found  requires it: -8, ONLY where the source is complete
                        over the window; otherwise declined.  Others 0.
                        NOTA neutral.
  T_pop    a defect signature across a release (tau 0.7)
             on other elements of the release and none outside it:
             the mode that names the defect 0, every other -4, NOTA -2.
             Found nowhere else: declined (it need not have struck yet).

A hypothesis inherits the expectations of the hypotheses it refines, so the
evidence that carried its parent is never counted for or against it again.
"""

from __future__ import annotations

import math

YEAR_S = 365.25 * 86400.0
MISS = -8.0
POP_MISS = -4.0
TERM_NAME = {"state": "T_check", "occurrence": "T_occ", "population": "T_pop"}


def expectations(sem, hyp: dict, *, lineage: bool = False) -> list[dict]:
    """Expectations of a hypothesis, resolved to (check, target, answer, strength)."""
    chain = [(hyp["mode"], hyp["location"], hyp.get("about"))]
    if lineage:
        chain += [(a["mode"], a["location"], a.get("about")) for a in hyp.get("lineage", [])]
    out, seen = [], set()
    for mode, loc, about in chain:
        for e in sem.mode(mode)["expects"]:
            anchor = about if e["from"] == "about" else loc
            if not anchor:
                continue
            for tgt in sem.role_walk(e["role"], anchor):
                if (e["check"], tgt) in seen:
                    continue
                seen.add((e["check"], tgt))
                out.append({"check": e["check"], "target": tgt, "answer": e["answer"], "strength": e["strength"],
                            "conclusive": e.get("conclusive", False),
                            "mode": mode, "anchor": anchor, "role": e["role"]})
    return out


def predicted(sem, hyp: dict, check_id: str, target: str) -> str | None:
    for e in expectations(sem, hyp, lineage=True):
        if e["check"] == check_id and e["target"] == target:
            return e["answer"]
    return None


def background(chk: dict) -> str | None:
    """What a hypothesis that predicts nothing about this check expects to see."""
    if chk["term_kind"] == "occurrence":
        return chk["absent_class"]
    if chk["term_kind"] == "population":
        return "this-element-only"
    return None


def answers_for(sem, hyps: dict[str, dict], check_id: str, target: str) -> dict[str, str | None]:
    bg = background(sem.checks()[check_id])
    out = {hid: predicted(sem, h, check_id, target) or bg for hid, h in hyps.items()}
    # "cause not documented" cannot show a conclusive answer (see acq_terms): if exactly one
    # non-conclusive class is predicted here, that is what it would show
    exp = [e for h in hyps.values() for e in expectations(sem, h) if e["check"] == check_id and e["target"] == target]
    open_cls = sorted({e["answer"] for e in exp if not e["conclusive"]})
    if any(e["conclusive"] for e in exp) and len(open_cls) == 1:
        for hid, h in hyps.items():
            if h.get("residual") and out[hid] is None:
                out[hid] = open_cls[0]
    return out


def coincidence_nats(chk: dict) -> float:
    rate = chk.get("background_rate") or 1.0
    return max(MISS, math.log(max(rate * chk["window_s"] / YEAR_S, 1e-12)))


def acq_terms(sem, hyps: dict[str, dict], acq_obs: list[dict]) -> list[dict]:
    terms = []
    for ob in acq_obs:
        cid, tgt = ob["check_id"], ob["target"]
        chk = sem.checks()[cid]
        kind = chk["term_kind"]
        observed = ob["answer"]["class"]
        if kind not in TERM_NAME or observed in ("unavailable", "refused"):
            continue
        name = f"{TERM_NAME[kind]}:{cid}({tgt})"
        preds = {hid: predicted(sem, h, cid, tgt) for hid, h in hyps.items()}
        vals: dict[str, float] = {}
        nota: float | str = "neutral"
        declined = None
        if kind == "state":
            vals = {hid: 0.0 if (p is None or p == observed) else MISS for hid, p in preds.items()}
            # a direct observation of a documented cause leaves no room for "cause not documented"
            if any(e["check"] == cid and e["target"] == tgt and e["answer"] == observed and e["conclusive"]
                   for h in hyps.values() for e in expectations(sem, h)):
                for hid, h in hyps.items():
                    if h.get("residual") and preds[hid] is None:
                        vals[hid] = MISS
        elif kind == "occurrence":
            absent = chk["absent_class"]
            if observed == absent:
                complete = ob["answer"].get("complete", True)
                if complete:
                    vals = {hid: MISS if p not in (None, absent) else 0.0 for hid, p in preds.items()}
                else:
                    vals = {hid: 0.0 for hid in preds}
                    declined = "source not complete over the window: absence does not count"
            else:
                co = coincidence_nats(chk)
                vals = {hid: 0.0 if p == observed else (MISS if p not in (None, absent) else co) for hid, p in preds.items()}
                # the event is itself a documented cause: "none of these" must then explain it as a coincidence too
                nota = co if any(e["check"] == cid and e["target"] == tgt and e["answer"] == observed and e["conclusive"]
                                 for h in hyps.values() for e in expectations(sem, h)) else -2.0
        else:
            if observed == "same-release-only":
                vals = {hid: 0.0 if p == observed else POP_MISS for hid, p in preds.items()}
                nota = -2.0
            else:
                vals = {hid: 0.0 for hid in preds}
                declined = "signature found on no other element: a defect need not have struck elsewhere yet"
        t = {"name": name, "tau": chk["tau"], "values": vals, "nota": nota, "observed": observed}
        if declined:
            t["declined"] = declined
        terms.append(t)
    return terms
