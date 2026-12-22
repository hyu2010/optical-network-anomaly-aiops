"""Interpretation of log lines the knowledge graph does not recognise.

Called only when the answer is an intermediate step with no documented cause.
This is the one place where the LLM sees raw device output, so it has its own
switch (`agent.interpreter.enabled`).  What it returns is provisional: it is
reported next to the committed answer, marked as unconfirmed.  It never enters
the main ledger and is never committed.  The LLM names a condition and a board
from closed lists; code decides whether a check can test them (`leads.py`).  A cause whose quote is
not found word for word in the line it cites is rejected.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ...llm.cache import CassetteMiss
from ...llm.provider import LLMUnavailable, parse_json
from ..leads import CONDITIONS

PROMPT = Path(__file__).resolve().parents[2] / "prompts" / "interpreter.v3.md"
MAX_CAUSES = 2
MIN_QUOTE = 6


def unrecognised_lines(acq_obs: list[dict]) -> list[dict]:
    """Log lines read in this case that match no event type: [{ne, time, text}], in time order."""
    seen, out = set(), []
    for o in acq_obs:
        for st in o.get("steps", []):
            for e in (st.get("fields") or {}).get("events", []) or []:
                key = (e["ne"], e["time"], e["text"])
                if e["type"] is None and key not in seen:
                    seen.add(key)
                    out.append({"ne": e["ne"], "time": e["time"], "text": e["text"]})
    return sorted(out, key=lambda e: e["time"])


def run(llm, established: str, findings: list[str], lines: list[dict], resources: list[str], *,
        max_lines: int = 20) -> dict[str, Any]:
    if llm is None or not llm.available("proposer") or not lines:
        return {"status": "abstain", "causes": [], "rejected": [], "reason": "no LLM configured" if lines else "no lines"}
    lines = lines[-max_lines:]
    prompt = (PROMPT.read_text()
              .replace("{established}", established)
              .replace("{findings}", "\n".join(f"- {x}" for x in findings) or "- none")
              .replace("{resources}", ", ".join(resources) or "none known")
              .replace("{lines}", "\n".join(f"{i}. {e['time']} {e['ne']} {e['text']}" for i, e in enumerate(lines, 1))))
    usage = {"input": 0, "output": 0}
    try:
        for _ in range(2):                    # an empty list without its reason is a malformed reply: ask once more
            resp = llm.chat("proposer", [{"role": "user", "content": prompt}], json_mode=True)
            usage = {k: usage[k] + (resp.get("usage") or {}).get(k, 0) for k in usage}
            out = parse_json(resp.get("content") or "")
            items = out.get("causes") or []
            if items or out.get("why_none"):
                break
        else:
            return {"status": "abstain", "causes": [], "rejected": [], "reason": "malformed reply, twice", "usage": usage}
    except (LLMUnavailable, CassetteMiss, ValueError, TypeError, AttributeError) as e:
        return {"status": "abstain", "causes": [], "rejected": [], "reason": f"{type(e).__name__}: {str(e)[:200]}"}
    causes, rejected = [], []
    for it in items if isinstance(items, list) else []:
        if not isinstance(it, dict):
            continue
        quote, cause = str(it.get("quote") or "").strip(), " ".join(str(it.get("cause") or "").split())[:300]
        try:
            line = lines[int(it.get("line")) - 1] if int(it.get("line")) >= 1 else None
        except (TypeError, ValueError, IndexError):
            line = None
        if line is None or len(quote) < MIN_QUOTE or quote not in line["text"] or not cause:
            rejected.append({"cause": cause, "quote": quote[:200], "reason": "the quote is not in the line it cites"})
            continue
        cond, res = str(it.get("condition") or "").lower(), str(it.get("resource") or "")
        conf = str(it.get("confidence") or "").lower()
        causes.append({"cause": cause, "quote": quote, "ne": line["ne"], "time": line["time"], "line": line["text"],
                       "inferred": " ".join(str(it.get("inferred") or "").split())[:300],
                       "condition": cond if cond in CONDITIONS else "other", "resource": res if res in resources else None,
                       "confidence": conf if conf in ("low", "medium", "high") else "low",
                       "confirm": " ".join(str(it.get("confirm") or "").split())[:300]})
    return {"status": "ok", "causes": causes[:MAX_CAUSES], "rejected": rejected, "reason": str(out.get("why_none") or "")[:300],
            "usage": usage}
