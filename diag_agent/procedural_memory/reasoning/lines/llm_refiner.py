"""LLM line of a refinement pass (doc 09 §7.2), guardrailed by the cause walk.

The cause walk has already reached the candidates over the knowledge graph.
The LLM may weigh only those: a key it invents is rejected, its mass goes to
the residual and a `pruned` node records it.  It sees the documented
expectations of each candidate and the parsed evidence held so far, never
the ledger and never raw device output.  Findings (device readings) are kept
apart from context (events near onset that are not known to have changed
anything), and the checks not run yet are listed as unknown.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ...llm.cache import CassetteMiss
from ...llm.provider import LLMUnavailable, parse_json

PROMPT = Path(__file__).resolve().parents[2] / "prompts" / "refiner.v3.md"


def _bullets(lines: list[str]) -> str:
    return "\n".join(f"- {x}" for x in lines) or "- none"


def run(sem, llm, parent: dict, children: dict[str, dict], findings: list[str], context: list[str],
        unchecked: list[str]) -> dict[str, Any]:
    base = {"line": "llm", "dist": {}, "hyps": {}, "pruned": [], "residual": 1.0}
    if llm is None or not llm.available("proposer") or not children:
        return dict(base, status="abstain", detail={"reason": "no LLM configured"})
    cand = []
    for key, h in sorted(children.items()):
        m = sem.mode(h["mode"])
        exp = "; ".join(f"{e['check']} would answer '{e['answer']}'" for e in m["expects"]) or "no documented check"
        cand.append(f"- `{key}`: {m['label']} ({m['fault_class']}, {m['grade'].lower()}). Predicts: {exp}.")
    prompt = (PROMPT.read_text()
              .replace("{leader}", f"{sem.mode(parent['mode'])['label']} at {parent['location']}")
              .replace("{candidates}", "\n".join(cand))
              .replace("{findings}", _bullets(findings))
              .replace("{context}", _bullets(context))
              .replace("{unchecked}", _bullets(unchecked)))
    try:
        resp = llm.chat("proposer", [{"role": "user", "content": prompt}], json_mode=True)
        out = parse_json(resp.get("content") or "")
        items = out.get("candidates") or []
        nota = float(out.get("nota") or 0.0)
    except (LLMUnavailable, CassetteMiss, ValueError, TypeError, AttributeError) as e:
        return dict(base, status="abstain", detail={"reason": f"{type(e).__name__}: {str(e)[:200]}"})
    dist: dict[str, float] = {}
    pruned = []
    rejected = 0.0
    rationale = {}
    for it in items:
        try:
            key, w = str(it.get("key")), max(0.0, float(it.get("weight") or 0.0))
        except (TypeError, ValueError, AttributeError):
            continue
        if key not in children:
            pruned.append({"key": key, "reason": "not reached by the cause walk (undocumented cause)", "weight": w})
            rejected += w
            continue
        dist[key] = dist.get(key, 0.0) + w
        rationale[key] = str(it.get("rationale", ""))[:300]
    for name in out.get("undocumented") or []:
        pruned.append({"key": str(name)[:60], "reason": "not a documented cause of the leader", "weight": 0.0})
    total = sum(dist.values()) + rejected + nota
    if total <= 0 or not dist:
        return dict(base, status="abstain", pruned=pruned, detail={"reason": "no usable weights"})
    usage = resp.get("usage") or {"input": 0, "output": 0}
    return {"line": "llm", "status": "ok", "dist": {k: v / total for k, v in dist.items()}, "hyps": {},
            "pruned": pruned, "residual": min(1.0, (rejected + nota) / total),
            "detail": {"rationale": rationale, "llm_calls": 1, "usage": usage, "raw": json.loads(json.dumps(out))}}
