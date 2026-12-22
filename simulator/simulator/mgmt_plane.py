"""Management plane of the test bed (docs/design/09 §6).

The alarm cascade of a fault says *what* is wrong.  For a non-physical fault
the evidence that says *why* is not in the alarm stream: it sits on the
devices (running configuration, change log, syslog, backup status) and in
the management systems (AAA sessions, controller jobs and actions).  This
module plants that state beside a recorded incident.  It adds no alarm and
changes no existing fault.

Tables (in the same incidents.db):
  mgmt_ne_state   one JSON document per NE: what the device would answer
  mgmt_records    time-stamped occurrences, by store:
                    syslog, change_log, alarm_history  on the device (read through the NE shell)
                    ctrl_action         in the controller (read through its API)
                    aaa, ctrl_job       feeds into the data lake
  mgmt_labels     the planted cause (ground truth; harness only)

Causes of a `config_mismatch` on an OTU receive port:
  stale_restore       the far end's SCC warm-resets and restores a stale backup
                      sub_cause: kd0417 | flash_fault | backup_disabled
  far_end_manual      an operator rolls the far end's overhead back by hand
  far_end_controller  the controller renders a correct request wrongly
  near_end_expected   an operator mistypes the expected trace at the near end
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS mgmt_ne_state (
    incident_id INTEGER NOT NULL,
    ne          TEXT NOT NULL,
    doc         TEXT NOT NULL,
    PRIMARY KEY (incident_id, ne)
);
CREATE TABLE IF NOT EXISTS mgmt_records (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    incident_id INTEGER NOT NULL,
    store       TEXT NOT NULL,      -- syslog | change_log | alarm_history | ctrl_action | aaa | ctrl_job
    ne          TEXT NOT NULL,
    resource    TEXT,
    t_event     TEXT NOT NULL,      -- ISO-8601 UTC, when it happened
    t_arrival   TEXT NOT NULL,      -- ISO-8601 UTC, when a management system could read it
    rtype       TEXT NOT NULL,      -- typed record: SCC_RESET, CONFIG_COMMIT, SESSION, ...
    seq         INTEGER,            -- per-NE sequence number (change_log)
    payload     TEXT NOT NULL       -- JSON
);
CREATE INDEX IF NOT EXISTS idx_mgmt_rec ON mgmt_records(incident_id, store, ne);
CREATE TABLE IF NOT EXISTS mgmt_labels (
    incident_id INTEGER PRIMARY KEY,
    cause       TEXT NOT NULL,
    cause_args  TEXT NOT NULL,
    truth       TEXT NOT NULL       -- JSON: the chain manifestation / mechanism / root
);
"""

CAUSES = ("stale_restore", "far_end_manual", "far_end_controller", "near_end_expected")
SUB_CAUSES = ("kd0417", "flash_fault", "backup_disabled")
RELEASE = "V100R022C00"
PATCHED = {"C", "E", "F"}                 # run V100R022C00SPC200, which fixes KD-0417


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _dt(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def intent_at(statements: list[dict], resource: str, item: str, at: datetime) -> str | None:
    for s in statements:
        if s["resource"] != resource or s["item"] != item:
            continue
        if _dt(s["valid-from"]) <= at and (s["valid-to"] is None or at < _dt(s["valid-to"])):
            return s["value"]
    return None


def build(topo, statements: list[dict], *, port: str, created_at: datetime, cause: str,
          cause_args: dict | None = None) -> dict:
    """Plant the management-plane state behind a config_mismatch on OTU rx `port`."""
    if cause not in CAUSES:
        raise ValueError(f"unknown cause {cause!r}; one of {CAUSES}")
    args = dict(cause_args or {})
    sub = args.get("sub_cause", "kd0417")
    herrings = set(args.get("herrings", ["operator_session", "controller_audit"]))
    t0 = created_at
    link = next(l for l in topo.otn_links.values() if f"{l.to_ne}.OTU.line_from_{l.from_ne}" == port)
    near, far = link.to_ne, link.from_ne
    tx_port = f"{far}.OTU.line_to_{near}"
    day = t0.replace(hour=2, minute=0, second=0, microsecond=0)
    last_good = day - timedelta(days=7) + timedelta(seconds=4)       # 7 days before the incident day, 02:00:04
    records: list[dict] = []
    seqs: dict[str, int] = {}

    def rec(store, ne, rtype, t, payload, resource=None, arrival=None):
        r = {"store": store, "ne": ne, "resource": resource, "t_event": _iso(t), "t_arrival": _iso(arrival or t),
             "rtype": rtype, "seq": None, "payload": payload}
        records.append(r)
        return r

    # ---- change log: one CONFIG_COMMIT per intent statement (the device once held the intent)
    by_commit: dict[tuple, list[dict]] = {}
    for s in statements:
        if "." not in s["resource"] and s["item"] == "backup.auto":
            continue
        ne = s["resource"].split(".", 1)[0]
        by_commit.setdefault((s["valid-from"], ne, s["resource"], s["origin"]), []).append(s)
    for (vf, ne, res, origin), items in sorted(by_commit.items()):
        if _dt(vf) > t0:
            continue
        rec("change_log", ne, "CONFIG_COMMIT", _dt(vf),
            {"origin": origin, "items": {i["item"]: i["value"] for i in items}}, resource=res)

    # ---- device state: every NE runs its intent as of onset, backs up nightly, logs routinely
    state: dict[str, dict] = {}
    for ne in sorted(topo.nes):
        cfg = {}
        for s in statements:
            if s["resource"].split(".", 1)[0] == ne or s["resource"] == ne:
                v = intent_at(statements, s["resource"], s["item"], t0)
                if v is not None:
                    cfg[f"{s['resource']}|{s['item']}"] = v
        state[ne] = {
            "release": RELEASE + ("SPC200" if ne in PATCHED else ""),
            "config": cfg,
            "backup": {"auto_backup": "enabled", "last_success": _iso(day + timedelta(seconds=3)),
                       "last_attempt": _iso(day + timedelta(seconds=1)), "last_attempt_state": "success"},
            "flash": {"bad_blocks": 0, "write_errors": 0, "free_pct": 61},
            "processes": {"dbbackupd": {"state": "running", "since": _iso(day - timedelta(days=40))}},
            "unstable_rx": [],
        }
        for d in range(7, -1, -1):
            rec("syslog", ne, "DB_BACKUP_OK", day - timedelta(days=d) + timedelta(seconds=3),
                {"text": "DBMS/6/BACKUP_OK: database backup completed"})

    def drop_backup_ok(ne: str, since: datetime) -> None:
        records[:] = [r for r in records if not (r["ne"] == ne and r["rtype"] == "DB_BACKUP_OK" and _dt(r["t_event"]) >= since)]

    def revert(ne: str, backup_time: datetime) -> list[str]:
        """Running configuration of `ne` becomes the intent as of `backup_time`."""
        changed = []
        for key in list(state[ne]["config"]):
            res, item = key.split("|")
            if item == "backup.auto":
                continue
            old = intent_at(statements, res, item, backup_time)
            if old is not None and old != state[ne]["config"][key]:
                state[ne]["config"][key] = old
                changed.append(key)
        return changed

    truth: dict = {}
    if cause == "stale_restore":
        if sub not in SUB_CAUSES:
            raise ValueError(f"unknown sub_cause {sub!r}; one of {SUB_CAUSES}")
        stall = last_good + timedelta(days=1) - timedelta(seconds=2)          # the first failed nightly run
        st = state[far]
        st["backup"].update(last_success=_iso(last_good), last_attempt=_iso(day + timedelta(seconds=1)))
        drop_backup_ok(far, last_good + timedelta(hours=1))
        if sub == "kd0417":
            st["backup"]["last_attempt_state"] = "in progress"
            st["processes"]["dbbackupd"] = {"state": "blocked", "since": _iso(stall)}
            other = next((n for n in sorted(topo.nes) if n not in PATCHED and n not in (far, "A")), None)
            if other:                                                         # a second, latent victim
                so = state[other]
                so["backup"].update(last_success=_iso(last_good + timedelta(days=1, seconds=1)),
                                    last_attempt_state="in progress")
                so["processes"]["dbbackupd"] = {"state": "blocked", "since": _iso(stall + timedelta(days=1))}
                drop_backup_ok(other, last_good + timedelta(days=1, hours=1))
            root = {"mode": "SW_DB_BACKUP_STALL", "location": f"{far}.SCC"}
        elif sub == "flash_fault":
            st["backup"]["last_attempt_state"] = "failed"
            st["flash"] = {"bad_blocks": 37, "write_errors": 112, "free_pct": 58}
            for d in range(6, -1, -1):
                rec("syslog", far, "DB_BACKUP_FAIL", day - timedelta(days=d) + timedelta(seconds=9),
                    {"text": "DBMS/3/BACKUP_FAIL: write error on flash:/db/backup.tmp (I/O error)"})
            root = {"mode": "SCC_FLASH_FAULT", "location": f"{far}.SCC"}
        else:
            off = last_good + timedelta(hours=8, minutes=15)
            st["backup"].update(auto_backup="disabled", last_attempt=_iso(last_good), last_attempt_state="success")
            st["processes"]["dbbackupd"] = {"state": "stopped", "since": _iso(off)}
            st["config"][f"{far}|backup.auto"] = "disabled"
            rec("change_log", far, "CONFIG_COMMIT", off, {"origin": "cli:noc-ops3", "items": {"backup.auto": "disabled"}},
                resource=far)
            root = {"mode": "AUTO_BACKUP_DISABLED", "location": far}
        reset = t0 - timedelta(seconds=113)
        changed = revert(far, last_good)
        rec("syslog", far, "SCC_RESET", reset,
            {"text": "SCC/4/RESET: warm reset, reason=watchdog(software exception in cfgd)", "reason": "watchdog"},
            arrival=t0 - timedelta(seconds=4))
        rec("syslog", far, "CFG_RESTORE", t0 - timedelta(seconds=2),
            {"text": f"CFG/5/RESTORE: configuration restored from backup db dated {_iso(last_good)}, "
                     f"{len(st['config']) * 11} items", "backup_date": _iso(last_good)})
        for key in sorted({k.split("|")[0] for k in changed if "|tx-" in k}):
            rec("syslog", far, "OH_APPLY", t0, {"text": f"OTU/5/OH_APPLY: {key} tx overhead applied"}, resource=key)
        truth = {"manifestation": {"mode": "OH_TX_WRONG", "location": tx_port},
                 "mechanism": {"mode": "CFG_REVERT_ON_RESET", "location": far}, "root": root}
    elif cause in ("far_end_manual", "far_end_controller"):
        before = t0 - timedelta(days=30)
        items = {}
        for item in ("tx-sapi", "tx-pt"):
            old = intent_at(statements, tx_port, item, before)
            state[far]["config"][f"{tx_port}|{item}"] = old
            items[item] = old
        if cause == "far_end_manual":
            rec("change_log", far, "CONFIG_COMMIT", t0 - timedelta(seconds=1), {"origin": "cli:noc-ops2", "items": items},
                resource=tx_port)
            herrings.discard("operator_session")
            rec("aaa", far, "SESSION", t0 - timedelta(minutes=8, seconds=50),
                {"user": "noc-ops2", "via": "cli", "login": _iso(t0 - timedelta(minutes=8, seconds=50)),
                 "logout": _iso(t0 + timedelta(seconds=20))})
            root = {"mode": "CFG_MANUAL_CHANGE", "location": far}
        else:
            rec("change_log", far, "CONFIG_COMMIT", t0 - timedelta(seconds=1),
                {"origin": "netconf:ctrl-01 job-8841", "items": items}, resource=tx_port)
            herrings.discard("controller_audit")
            rec("ctrl_job", far, "JOB", t0 - timedelta(seconds=25),
                {"job": "job-8841", "kind": "template-apply", "release": "4.2", "end": _iso(t0 - timedelta(seconds=1))})
            rec("ctrl_action", far, "EDIT_CONFIG", t0 - timedelta(seconds=1),
                {"job": "job-8841", "op": "edit-config", "resource": tx_port, "requested": "template STD26",
                 "rendered": items}, resource=tx_port)
            root = {"mode": "CTRL_MISPROVISION", "location": far}
        rec("syslog", far, "OH_APPLY", t0, {"text": f"OTU/5/OH_APPLY: {tx_port} tx overhead applied"}, resource=tx_port)
        truth = {"manifestation": {"mode": "OH_TX_WRONG", "location": tx_port}, "mechanism": root, "root": root}
    else:  # near_end_expected
        good = intent_at(statements, port, "exp-sapi", t0) or ""
        bad = good[:-1] + ("5" if not good.endswith("5") else "4")
        state[near]["config"][f"{port}|exp-sapi"] = bad
        rec("change_log", near, "CONFIG_COMMIT", t0 - timedelta(seconds=1),
            {"origin": "cli:noc-ops4", "items": {"exp-sapi": bad}}, resource=port)
        rec("aaa", near, "SESSION", t0 - timedelta(minutes=3),
            {"user": "noc-ops4", "via": "cli", "login": _iso(t0 - timedelta(minutes=3)), "logout": _iso(t0 + timedelta(seconds=40))})
        root = {"mode": "CFG_MANUAL_CHANGE", "location": near}
        truth = {"manifestation": {"mode": "OH_EXPECT_MISSET", "location": port}, "mechanism": root, "root": root}

    # ---- red herrings: plausible, innocent occurrences at the far end shortly before onset
    if "operator_session" in herrings:
        rec("aaa", far, "SESSION", t0 - timedelta(minutes=8, seconds=50),
            {"user": "noc-ops2", "via": "cli", "login": _iso(t0 - timedelta(minutes=8, seconds=50)),
             "logout": _iso(t0 - timedelta(minutes=3, seconds=15))})
    if "controller_audit" in herrings:
        rec("ctrl_job", far, "JOB", t0 - timedelta(seconds=150),
            {"job": "job-8841", "kind": "audit", "release": "4.2", "end": _iso(t0 - timedelta(seconds=128))})
        rec("ctrl_action", far, "GET_CONFIG", t0 - timedelta(seconds=140),
            {"job": "job-8841", "op": "get-config", "resource": far})

    # ---- sequence numbers of the change log, per NE, in time order (a complete, contiguous log)
    records.sort(key=lambda r: (r["t_event"], r["store"], r["ne"], r["rtype"]))
    for r in records:
        if r["store"] == "change_log":
            seqs[r["ne"]] = seqs.get(r["ne"], 20380) + 1
            r["seq"] = seqs[r["ne"]]
    if args.get("log_gap"):                                    # variant: the far end's change log lost records
        for r in records:
            if r["store"] == "change_log" and r["ne"] == far and _dt(r["t_event"]) > t0 - timedelta(days=6):
                r["seq"] += 3
    return {"labels": {"cause": cause, "cause_args": args, "truth": truth}, "ne_state": state, "records": records,
            "near": near, "far": far, "port": port, "tx_port": tx_port}


def store(conn: sqlite3.Connection, incident_id: int, built: dict) -> None:
    conn.executescript(SCHEMA)
    for t in ("mgmt_ne_state", "mgmt_records", "mgmt_labels"):
        conn.execute(f"DELETE FROM {t} WHERE incident_id = ?", (incident_id,))
    conn.executemany("INSERT INTO mgmt_ne_state VALUES (?,?,?)",
                     [(incident_id, ne, json.dumps(doc, sort_keys=True)) for ne, doc in built["ne_state"].items()])
    conn.executemany(
        "INSERT INTO mgmt_records (incident_id, store, ne, resource, t_event, t_arrival, rtype, seq, payload) "
        "VALUES (?,?,?,?,?,?,?,?,?)",
        [(incident_id, r["store"], r["ne"], r["resource"], r["t_event"], r["t_arrival"], r["rtype"], r["seq"],
          json.dumps(r["payload"], sort_keys=True)) for r in built["records"]])
    lab = built["labels"]
    conn.execute("INSERT INTO mgmt_labels VALUES (?,?,?,?)",
                 (incident_id, lab["cause"], json.dumps(lab["cause_args"], sort_keys=True),
                  json.dumps(lab["truth"], sort_keys=True)))
    conn.commit()


def has_mgmt(conn: sqlite3.Connection, incident_id: int) -> bool:
    try:
        return conn.execute("SELECT 1 FROM mgmt_ne_state WHERE incident_id = ? LIMIT 1", (incident_id,)).fetchone() is not None
    except sqlite3.OperationalError:
        return False
