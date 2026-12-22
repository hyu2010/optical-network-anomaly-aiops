"""Parsers of device output (doc 09 §5.2): text -> fields.

Parse rules are attributes of a method (rules A1-A3): they are read in
place by the executor and nothing walks to them.  Log lines are recognised
by the patterns of the `optx:LogEventType` entities held in the graph, so a
new event type is a KB change, not a code change.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _dt(s: str) -> datetime:
    d = datetime.fromisoformat(s.strip().replace("Z", "+00:00").replace(" ", "T"))
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def _kv(text: str) -> dict[str, str]:
    """'  Key name   : value   Other key : value' lines -> {key: value}."""
    out: dict[str, str] = {}
    for line in text.splitlines():
        for m in re.finditer(r"([A-Z][A-Za-z ]+?)\s*:\s+(\S(?:.*?\S)?)(?=\s{2,}[A-Z][A-Za-z ]+?\s*:\s|\s*$)", line):
            out[m.group(1).strip().lower().replace(" ", "_")] = m.group(2).strip()
    return out


def version(text: str, ctx: dict) -> dict:
    m = re.search(r"release (\S+)", text)
    return {"release": m.group(1) if m else None}


def otu_overhead(text: str, ctx: dict) -> dict:
    kv = _kv(text)
    out: dict[str, Any] = {"port": kv.get("port")}
    if "transmitted_sapi" in kv:
        out["transmitted"] = {"sapi": kv["transmitted_sapi"], "pt": kv.get("transmitted_pt")}
    if "expected_sapi" in kv:
        out["expected"] = {"sapi": kv["expected_sapi"], "pt": kv.get("expected_pt")}
        out["received"] = {"sapi": kv.get("received_sapi"), "pt": kv.get("received_pt")}
        out["tim_action"] = kv.get("tim_action")
    if len(out) == 1:
        out["error"] = text.strip()[:200]
    return out


def change_log(text: str, ctx: dict) -> dict:
    pat = re.compile(ctx["sem"].event_types()["CONFIG_COMMIT"]["pattern"])
    recs = []
    for line in text.splitlines():
        m = pat.search(line)
        if m:
            items = dict(kv.split("=", 1) for kv in m.group("items").split() if "=" in kv)
            recs.append({"seq": int(m.group("seq")), "time": _iso(_dt(m.group("time"))), "origin": m.group("origin").strip(),
                         "resource": m.group("resource"), "items": items})
    out: dict[str, Any] = {"records": recs, "seq_range": None, "contiguous": None}
    m = re.search(r"Log sequence on this element: (\d+)\.\.(\d+) \((.+?)\)", text)
    if m:
        out["seq_range"] = [int(m.group(1)), int(m.group(2))]
        out["contiguous"] = m.group(3) == "contiguous"
    return out


def syslog(text: str, ctx: dict) -> dict:
    types = {k: v for k, v in ctx["sem"].event_types().items() if v["kind"] == "log-event" and v["pattern"]}
    year = _dt(ctx["t_iso"]).year
    events = []
    counts: dict[str, int] = {}
    for line in text.splitlines():
        m = re.match(r"\s*([A-Z][a-z]{2} +\d+ \d\d:\d\d:\d\d) (\S+) (.*)$", line)
        if not m:
            continue
        when = datetime.strptime(f"{year} {m.group(1)}", "%Y %b %d %H:%M:%S").replace(tzinfo=timezone.utc)
        if when > _dt(ctx["t_iso"]):                       # a log read in January of lines written in December
            when = when.replace(year=year - 1)
        for tid, t in types.items():
            mm = re.search(t["pattern"], m.group(3))
            if mm:
                events.append({"time": _iso(when), "ne": m.group(2), "type": tid, "attrs": mm.groupdict(),
                               "text": m.group(3)})
                counts[tid] = counts.get(tid, 0) + 1
                break
        else:
            events.append({"time": _iso(when), "ne": m.group(2), "type": None, "attrs": {}, "text": m.group(3)})
    return {"events": events, **counts}


def db_backup(text: str, ctx: dict) -> dict:
    kv = _kv(text)
    last = kv.get("last_successful_backup")
    att = (kv.get("last_attempt") or "").split(",")
    out: dict[str, Any] = {"auto_backup": kv.get("auto_backup"), "last_success_iso": None, "age_h": None,
                           "last_attempt_iso": None, "last_attempt_state": att[1].strip() if len(att) > 1 else None}
    if last:
        out["last_success_iso"] = _iso(_dt(last))
        out["age_h"] = round((_dt(ctx["t_iso"]) - _dt(last)).total_seconds() / 3600.0, 1)
    if att and att[0].strip():
        out["last_attempt_iso"] = _iso(_dt(att[0]))
    return out


def flash(text: str, ctx: dict) -> dict:
    kv = _kv(text)
    return {"bad_blocks": int(kv.get("bad_blocks", 0)), "write_errors": int(kv.get("write_errors", 0)),
            "free_pct": int(str(kv.get("free_space", "0")).rstrip("%") or 0)}


def process(text: str, ctx: dict) -> dict:
    kv = _kv(text)
    return {"process": kv.get("process"), "state": kv.get("state"),
            "since_iso": _iso(_dt(kv["since"])) if kv.get("since") else None}


def running_config(text: str, ctx: dict) -> dict:
    items = {}
    for line in text.splitlines():
        p = line.split()
        if len(p) >= 3:
            items[f"{p[0]}|{p[1]}"] = " ".join(p[2:])
    return {"items": items}


def ctrl_actions(rows: list[dict], ctx: dict) -> dict:
    return {"actions": [{"id": r["id"], "time": r["t"], "op": r["op"], "job": r.get("job"), "resource": r.get("resource"),
                         "requested": r.get("requested"), "rendered": r.get("rendered")} for r in rows]}


def alarm_history(text: str, ctx: dict) -> dict:
    rows = []
    for m in re.finditer(r"^ +Raised (\S+ \S+)  Cleared (-|\S+ \S+)\s+(\S+)  info (.*)$", text, re.M):
        rows.append({"raised": _iso(_dt(m.group(1))), "cleared": None if m.group(2) == "-" else _iso(_dt(m.group(2))),
                     "name": m.group(3), "info": m.group(4).strip()})
    m = re.search(r"is kept since (\d\S+ \S+)", text)
    return {"alarms": rows, "since": _iso(_dt(m.group(1))) if m else None}


PARSERS = {"alarm_history": alarm_history, "version": version, "otu_overhead": otu_overhead, "change_log": change_log, "syslog": syslog,
           "db_backup": db_backup, "flash": flash, "process": process, "running_config": running_config,
           "ctrl_actions": ctrl_actions}
