"""Testing a lead: a possible cause the knowledge graph does not document (doc 11).

A lead comes from the LLM's reading of an unrecognised log line.  Code, not the
LLM, decides which check can test it and what the answer means.  Its small
ledger is conditional on the committed step and separate from the main one: it
weighs the lead against "cause not documented" and changes nothing else.
A lead is never committed, whatever its share: a person approves it.
"""

from __future__ import annotations

import json
import math
import re

CHECK_FOR = {"hardware-alarm": "CHK_BOARD_ALARM_HISTORY"}      # condition named by the lead -> check
CONDITIONS = (*CHECK_FOR, "other")
START_SHARE = 0.20                                             # hand-set, the same for every lead
NATS = {"supported": (0.0, -2.0), "refuted": (-4.0, 0.0), "inconclusive": (0.0, 0.0)}   # (lead, not documented)
_ID = re.compile(r"\b[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+\b")


def share(status: str) -> float:
    a, b = NATS[status]
    x, y = START_SHARE * math.exp(a), (1 - START_SHARE) * math.exp(b)
    return round(x / (x + y), 4)


def match(sem, lead: dict) -> tuple[str, str] | None:
    """The check that can test this lead, or None.  Only a remote check that interrupts nothing is allowed."""
    cid = CHECK_FOR.get(lead.get("condition") or "")
    chk = sem.checks().get(cid) if cid else None
    if not chk or not lead.get("resource") or not chk["remote"] or chk["interrupting"]:
        return None
    return cid, lead["resource"]


def weigh(lead: dict, answer: dict, failed_at: str) -> tuple[str, str]:
    """(status, why) of a lead, from the answer of CHK_BOARD_ALARM_HISTORY.  Times are ISO-8601 UTC strings."""
    if answer["class"] in ("unavailable", "refused"):
        return "inconclusive", f"the check could not run: {answer['detail']}"
    at = answer["attrs"]
    ids = set(_ID.findall(lead["line"]))
    if not ids:
        return "inconclusive", "the quoted line names no alarm that could be looked up"
    same = [r for r in at["alarms"] if ids & set(_ID.findall(f"{r['name']} {r['info']}"))]
    names = ", ".join(sorted(ids))
    if not same:
        if at["complete"]:
            return "refuted", f"the alarm history is complete over the window and has no record of {names}"
        return "inconclusive", f"no record of {names}, but the alarm history does not cover the whole window"
    fit = next((r for r in same if at["window"][0] <= r["raised"] <= failed_at), None)
    if fit:
        return "supported", f"{fit['name']} ({fit['info']}) was raised at {fit['raised']}, before the failed step at {failed_at}"
    r = same[0]
    if r["raised"] < at["window"][0]:
        return "inconclusive", f"{r['name']} ({r['info']}) has been there since {r['raised']}, long before the failure"
    return "inconclusive", f"{r['name']} ({r['info']}) was raised at {r['raised']}, after the failed step at {failed_at}"


def text(lead: dict) -> str:
    """The lead in the incident report."""
    s = {"supported": "SUPPORTED, AWAITING APPROVAL", "refuted": "REFUTED", "inconclusive": "NOT CONFIRMED",
         "unchecked": "NOT CONFIRMED"}[lead["status"]]
    out = f" LEAD {lead['n']}, proposed by the LLM: {lead['cause']} Based on: \"{lead['quote']}\". {s}: {lead['why']}."
    if lead["status"] == "supported":
        out += " This shows that the condition existed, not that it caused the failure."
    if lead["status"] in ("inconclusive", "unchecked") and lead.get("confirm"):
        out += f" The LLM suggests: {lead['confirm']}"
    return out


def draft_ttl(incident_no: str, lead: dict, effect_mode: str, by: str, reason: str, at: str) -> str:
    """A draft knowledge entry for an approved lead.  For a person to complete; never loaded by the agent."""
    q = lambda s: json.dumps(str(s), ensure_ascii=False)
    mid = f"DRAFT_{incident_no}_{lead['n']}"
    note = " ".join(f"Incident {incident_no}, approved by {by} at {at}. Reason: {reason or '-'}. "
                    f"Log line: {lead['line']}. Check: {lead['why']}.".split())
    return f"""# DRAFT, not loaded by the agent. Before moving it into a KB file, complete at least:
# the name, the fault class, the share, the base rate, what a check would answer (dx:expects), the advice.
@prefix dx:   <https://optical-aiops.example/ns/diagnosis#> .
@prefix kb:   <https://optical-aiops.example/kb#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .

kb:{mid} a dx:FaultMode ; rdfs:label {q(lead['cause'])}@en ;
    dx:grade dx:Root ; dx:refinementOnly true ;
    rdfs:comment {q(note)}@en .
kb:CL_{mid} a dx:CauseLink ; dx:effectMode kb:{effect_mode} ; dx:causeMode kb:{mid} ; dx:linkKind "causes" .
"""
