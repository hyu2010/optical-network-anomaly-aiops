"""Answer classifiers (doc 09 §5.3): parsed fields + the map -> an answer class.

A check's answer is a class, because that is what a hypothesis predicts
(`dx:Expectation`).  Classifying needs the map: an overhead value is only
"wrong" against the intent, and "the value intended before the last change"
is a bitemporal read of the intent.  The device reading and the map's
intent are two claims, each with its time and provenance; neither is
assumed to be the truth.
"""

from __future__ import annotations

from typing import Any


def _pair(d: dict | None) -> tuple:
    return ((d or {}).get("sapi"), (d or {}).get("pt"))


def _intent_pair(sem, port: str, prefix: str, as_of: str) -> tuple:
    a, b = sem.intent(port, f"{prefix}-sapi", as_of), sem.intent(port, f"{prefix}-pt", as_of)
    return (a["value"] if a else None, b["value"] if b else None)


def _earlier(sem, port: str, item: str, value: str | None, as_of: str) -> dict | None:
    """The earlier intent statement of (port, item) that had this value, if any."""
    cur = sem.intent(port, item, as_of)
    for st in sem.intent_history(port, item):
        if st["value"] == value and (cur is None or st["id"] != cur["id"]) and st["from"] < (cur or st)["from"]:
            return st
    return None


def release(sem, target: str, steps: dict, ctx: dict) -> dict:
    rel = steps["v1"].get("release")
    return {"class": rel or "unknown", "detail": f"{ctx['ne']} runs {rel}", "attrs": {"release": rel}}


def oh_read(sem, target: str, steps: dict, ctx: dict) -> dict:
    r1, r2, now = steps["r1"], steps["r2"], ctx["t_iso"]
    if "error" in r1:
        return {"class": "unavailable", "detail": r1["error"], "attrs": {}}
    if "transmitted" in r1:
        got, want = _pair(r1["transmitted"]), _intent_pair(sem, target, "tx", now)
        old = _earlier(sem, target, "tx-sapi", got[0], now) if got != want else None
        cls = "tx-as-intended" if got == want else "tx-differs"
        return {"class": cls,
                "detail": f"transmitted {got[0]} / {got[1]}; intent {want[0]} / {want[1]}"
                          + (f"; equals the value intended until {old['to']}" if old else ""),
                "attrs": {"side": "tx", "transmitted": list(got), "intent": list(want),
                          "pattern": "earlier-intent" if old else ("arbitrary" if got != want else None),
                          "earlier_until": old["to"] if old else None}}
    peers = sem.role_walk("PEER_TX_PORT", target)
    peer = peers[0] if peers else None
    exp, rx, rx2 = _pair(r1.get("expected")), _pair(r1.get("received")), _pair(r2.get("received"))
    want_exp = _intent_pair(sem, target, "exp", now)
    want_tx = _intent_pair(sem, peer, "tx", now) if peer else (None, None)
    others = {v for res, v in sem.intent_values("tx-sapi", now).items() if res != peer}
    old = _earlier(sem, peer, "tx-sapi", rx[0], now) if peer and rx != want_tx else None
    pattern = None
    if rx != rx2:
        cls = "unstable"
    elif rx == want_tx and exp == want_exp:
        cls = "match"
    elif rx == want_tx:
        cls, pattern = "expect-wrong", "arbitrary"
    elif rx[0] in others and not old:
        cls, pattern = "other-trail", "other-trail"
    else:
        cls, pattern = "tx-wrong", ("earlier-intent" if old else "arbitrary")
    return {"class": cls,
            "detail": f"expected {exp[0]} / {exp[1]} ({'=' if exp == want_exp else '≠'} intent); received {rx[0]} / {rx[1]} "
                      f"({'=' if rx == want_tx else '≠'} intent of {peer}); {'stable' if rx == rx2 else 'unstable'}"
                      + (f"; received equals the value intended for {peer} until {old['to']}" if old else ""),
            "attrs": {"side": "rx", "expected": list(exp), "received": list(rx), "intent_expected": list(want_exp),
                      "intent_peer_tx": list(want_tx), "peer": peer, "stable": rx == rx2, "pattern": pattern,
                      "earlier_until": old["to"] if old else None}}


def change_log(sem, target: str, steps: dict, ctx: dict) -> dict:
    recs = steps["c1"]["records"]
    last = (steps["c2"]["records"] or [None])[-1]
    contiguous = steps["c1"].get("contiguous")
    origins = sorted({r["origin"] for r in recs})
    if any(o.startswith("cli:") or o.startswith("console:") for o in origins):
        cls = "user"
    elif any(o.startswith("netconf:") for o in origins):
        cls = "controller"
    else:
        cls = "none"
    detail = (f"{len(recs)} record(s) on {target} in the window" + (f", origin {', '.join(origins)}" if origins else "")
              + f"; log {'contiguous' if contiguous else 'NOT contiguous'}"
              + (f"; last change seq {last['seq']} at {last['time']} by {last['origin']}" if last else ""))
    return {"class": cls, "detail": detail, "complete": bool(contiguous),
            "attrs": {"records": recs, "last": last, "contiguous": contiguous, "seq_range": steps["c1"].get("seq_range"),
                      "window": [ctx["t_from"], ctx["t_to"]]}}


def ctrl_actions(sem, target: str, steps: dict, ctx: dict) -> dict:
    acts = steps["a1"]["actions"]
    edits = [a for a in acts if a["op"] == "edit-config"]
    if edits:
        e = edits[-1]
        return {"class": "edit", "complete": True,
                "detail": f"{e['job']} edit-config on {e['resource']}: requested {e['requested']}, rendered {e['rendered']}",
                "attrs": {"actions": acts, "edit": e, "misrendered": bool(e.get("requested")) and "STD" in str(e["requested"])}}
    return {"class": "none", "complete": True,
            "detail": f"{len(acts)} action(s) on {target} in the window, none of them an edit",
            "attrs": {"actions": acts}}


def restart_events(sem, target: str, steps: dict, ctx: dict) -> dict:
    ev = steps["l1"]["events"]
    reset = next((e for e in ev if e["type"] == "SCC_RESET"), None)
    restore = next((e for e in ev if e["type"] == "CFG_RESTORE"), None)
    applied = sorted(e["attrs"]["port"] for e in ev if e["type"] == "OH_APPLY")
    attrs: dict[str, Any] = {"events": [{k: e[k] for k in ("time", "type", "attrs")} for e in ev if e["type"]],
                             "window": [ctx["t_from"], ctx["t_to"]]}
    if reset is None:
        return {"class": "none", "complete": True, "detail": f"no restart of {target} in the window", "attrs": attrs}
    attrs.update(reset_time=reset["time"], reset_reason=reset["attrs"].get("reason"), oh_applied=applied)
    if restore is None:
        return {"class": "reset-only", "complete": True,
                "detail": f"{target} restarted at {reset['time']} ({attrs['reset_reason']}) without a restore", "attrs": attrs}
    bdate = restore["attrs"]["backup_date"]
    attrs.update(restore_time=restore["time"], backup_date=bdate)
    about = ctx.get("about")
    last = None
    if about:
        for item in ("tx-sapi", "exp-sapi"):
            last = last or sem.intent(about, item, ctx["t_iso"])
    stale = bool(last and bdate[:19] < last["from"][:19])
    attrs.update(backup_older_than_last_change=stale, last_change=last["from"] if last else None)
    return {"class": "reset+restore", "complete": True,
            "detail": f"{target} restarted at {reset['time']} ({attrs['reset_reason']}) and restored the backup of {bdate}"
                      + (f", which is older than the last change of {about} ({last['from']})" if stale else ""),
            "attrs": attrs}


def db_backup(sem, target: str, steps: dict, ctx: dict) -> dict:
    s1, s2, s3 = steps.get("s1", {}), steps.get("s2", {}), steps.get("s3", {})
    cls = ctx["answer"]
    bits = [f"auto backup {s1.get('auto_backup')}", f"last success {s1.get('last_success_iso')} ({s1.get('age_h')} h ago)"]
    if s2:
        bits.append(f"flash: {s2.get('bad_blocks')} bad blocks, {s2.get('write_errors')} write errors")
    if s3:
        bits.append(f"dbbackupd {s3.get('state')} since {s3.get('since_iso')}; {s3.get('DB_BACKUP_FAIL', 0)} DB_BACKUP_FAIL event(s)")
    return {"class": cls, "detail": "; ".join(bits),
            "attrs": {"auto_backup": s1.get("auto_backup"), "last_success": s1.get("last_success_iso"), "age_h": s1.get("age_h"),
                      "bad_blocks": s2.get("bad_blocks"), "write_errors": s2.get("write_errors"),
                      "process_state": s3.get("state"), "process_since": s3.get("since_iso"),
                      "fail_events": s3.get("DB_BACKUP_FAIL", 0) if s3 else None}}


def population(sem, target: str, steps: dict, ctx: dict) -> dict:
    rows = []
    for ne, st in sorted(ctx["per_ne"].items()):
        b, p = st.get("p2", {}), st.get("p3", {})
        sig = b.get("auto_backup") == "enabled" and (b.get("age_h") or 0) > 24 and p.get("state") == "blocked"
        rows.append({"ne": ne, "release": st.get("p1", {}).get("release"), "last_success": b.get("last_success_iso"),
                     "process": p.get("state"), "signature": bool(sig), "reachable": "error" not in st})
    mine = next((r for r in rows if r["ne"] == target), None)
    rel = mine["release"] if mine else None
    same = [r["ne"] for r in rows if r["ne"] != target and r["release"] == rel and r["signature"]]
    peers = [r["ne"] for r in rows if r["ne"] != target and r["release"] == rel]
    outside = [r["ne"] for r in rows if r["release"] != rel and r["signature"]]
    cls = "same-release-only" if same and not outside else "this-element-only"
    return {"class": cls,
            "detail": f"signature on {', '.join([target] + same)} of {{{', '.join(sorted([target] + peers))}}} running {rel}; "
                      f"{'none' if not outside else ', '.join(outside)} on other releases",
            "attrs": {"rows": rows, "release": rel, "same_release": same, "exposed": sorted(peers), "outside": outside}}


def config_drift(sem, target: str, steps: dict, ctx: dict) -> dict:
    running = steps["d1"]["items"]
    drift = []
    for (res, item), st in sorted(sem.intent_items(target, ctx["t_iso"]).items()):
        have = running.get(f"{res}|{item}")
        if have is not None and have != st["value"]:
            drift.append({"resource": res, "item": item, "running": have, "intent": st["value"],
                          "intent_from": st["from"], "origin": st["origin"]})
    bdate = (ctx.get("facts") or {}).get("backup_date")
    in_db = [d for d in drift if d["item"] != "backup.auto"]      # a system setting, not part of the restored database
    if not drift:
        cls = "no-drift"
    elif bdate and all(d["intent_from"][:19] > bdate[:19] for d in in_db):
        cls = "after-backup-only"
    else:
        cls = "other-drift"
    return {"class": cls,
            "detail": f"{len(drift)} item(s) differ from the intent"
                      + (f"; all were committed after the backup date {bdate}" if cls == "after-backup-only" else ""),
            "attrs": {"drift": drift, "backup_date": bdate}}


def log_class(sem, target: str, steps: dict, ctx: dict) -> dict:
    """Generic log search: the method script lists [event type, answer class]; the first type found decides.
    The detail never quotes a raw line, because it is shown to the LLM; the raw output stays in the step trace."""
    ev = [e for st in steps.values() for e in st.get("events", [])]
    known = [e for e in ev if e["type"]]
    unknown = len(ev) - len(known)
    hit = next(((t, c) for t, c in ctx["answers"] if any(e["type"] == t for e in known)), None)
    first = next(e for e in known if e["type"] == hit[0]) if hit else None
    detail = f"{hit[0]} on {target} at {first['time']}" if hit else f"no documented event on {target} in the window"
    if unknown:
        detail += f"; {unknown} log line(s) not recognised"
    return {"class": hit[1] if hit else "none", "detail": detail,
            "attrs": {"events": [{k: e[k] for k in ("time", "type", "attrs")} for e in known], "unrecognised": unknown,
                      "hit_time": first["time"] if first else None,
                      "window": [ctx["t_from"], ctx["t_to"]]}}


def alarm_history(sem, target: str, steps: dict, ctx: dict) -> dict:
    """Which hardware alarms did the board have in the window?  What they mean for a case is decided elsewhere."""
    f = next(iter(steps.values()))
    complete = bool(f["since"]) and f["since"] <= ctx["t_from"]
    names = ", ".join(f"{r['name']} ({r['info']}) since {r['raised']}" for r in f["alarms"]) or "none"
    return {"class": "alarms" if f["alarms"] else "none",
            "detail": f"hardware alarms on {target} in the window: {names}" + ("" if complete else "; history incomplete"),
            "attrs": {"alarms": f["alarms"], "complete": complete, "window": [ctx["t_from"], ctx["t_to"]]}}


CLASSIFIERS = {"alarm_history": alarm_history, "release": release, "oh_read": oh_read, "change_log": change_log, "ctrl_actions": ctrl_actions,
               "restart_events": restart_events, "db_backup": db_backup, "population": population,
               "config_drift": config_drift, "log_class": log_class}
