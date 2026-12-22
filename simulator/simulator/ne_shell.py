"""Mock devices of the test bed: the NE shell and the controller API.

`NeShell.run(ne, command, at)` answers a small set of read-only `display`
commands as an SSH session to the element would, rendered from the planted
management-plane state (`mgmt_plane`).  `ControllerApi` does the same for the
controller's action log.  The syntax is the emulator's own.  It is styled on
a vendor command line but is not a claim about any product.

Nothing recorded after `at` is ever shown: a session at 09:31 cannot read a
log line of 09:40.
"""

from __future__ import annotations

import json
import re
import shlex
import sqlite3
from datetime import datetime, timezone


class ShellError(RuntimeError):
    pass


def _dt(s: str) -> datetime:
    s = s.strip().replace("Z", "+00:00")
    d = datetime.fromisoformat(s)
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def _ts(iso: str) -> str:
    return _dt(iso).strftime("%Y-%m-%d %H:%M:%S")


def _syslog_ts(iso: str) -> str:
    return _dt(iso).strftime("%b %d %H:%M:%S")


class _Plane:
    def __init__(self, db_path: str, incident_id: int):
        self.db_path, self.incident_id = db_path, int(incident_id)
        self._conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, check_same_thread=False)

    def available(self) -> bool:
        try:
            return self._conn.execute("SELECT 1 FROM mgmt_ne_state WHERE incident_id = ? LIMIT 1",
                                      (self.incident_id,)).fetchone() is not None
        except sqlite3.OperationalError:
            return False

    def nes(self) -> list[str]:
        return [r[0] for r in self._conn.execute("SELECT ne FROM mgmt_ne_state WHERE incident_id = ? ORDER BY ne",
                                                 (self.incident_id,))]

    def state(self, ne: str) -> dict:
        r = self._conn.execute("SELECT doc FROM mgmt_ne_state WHERE incident_id = ? AND ne = ?",
                               (self.incident_id, ne)).fetchone()
        if r is None:
            raise ShellError(f"no route to host {ne}")
        return json.loads(r[0])

    def records(self, store: str, ne: str | None, at: datetime, *, t_from: datetime | None = None,
                t_to: datetime | None = None, resource: str | None = None, by_arrival: bool = False) -> list[dict]:
        q = "SELECT id, ne, resource, t_event, t_arrival, rtype, seq, payload FROM mgmt_records " \
            "WHERE incident_id = ? AND store = ?"
        args: list = [self.incident_id, store]
        if ne:
            q += " AND ne = ?"
            args.append(ne)
        out = []
        for i, n, res, te, ta, rt, seq, pl in self._conn.execute(q + " ORDER BY t_event, id", args):
            t = _dt(ta if by_arrival else te)
            if _dt(ta if by_arrival else te) > at or (t_from and t < t_from) or (t_to and t > t_to):
                continue
            if resource and res != resource:
                continue
            out.append({"id": i, "ne": n, "resource": res, "t_event": te, "t_arrival": ta, "rtype": rt, "seq": seq,
                        "payload": json.loads(pl)})
        return out

    def close(self) -> None:
        self._conn.close()


class NeShell(_Plane):
    """The devices, as seen from an SSH session."""

    COMMANDS = ("display version", "display otu-overhead", "display config-change-log", "display logbuffer",
                "display database backup-status", "display flash health", "display process",
                "display current-configuration", "display alarm history")

    def run(self, ne: str, command: str, at: str) -> str:
        now = _dt(at)
        st = self.state(ne)
        cmd, _, flt = command.partition("|")
        words = shlex.split(cmd)
        include = None
        if flt.strip():
            m = re.match(r"\s*include\s+(.+)$", flt)
            if not m:
                raise ShellError(f"Error: unrecognized filter '{flt.strip()}'")
            include = re.compile(m.group(1).strip())
        if words[:1] != ["display"] or len(words) < 2:
            raise ShellError("Error: only display commands are permitted on this session")
        sub = words[1]
        if sub == "version":
            out = [f"OptiX OSN 9800 system software, release {st['release']}", f"NE {ne} uptime is running"]
        elif sub == "otu-overhead":
            out = self._overhead(ne, st, words[2] if len(words) > 2 else "")
        elif sub == "config-change-log":
            out = self._change_log(ne, words[2:], now)
        elif sub == "logbuffer":
            out = self._logbuffer(ne, words[2:], now)
        elif sub == "alarm" and words[2:4] == ["history", "board"] and len(words) > 4:
            out = self._alarm_history(ne, st, words[4], words[5:], now)
        elif sub == "database" and words[2:3] == ["backup-status"]:
            b = st["backup"]
            out = [f"  Auto backup            : {b['auto_backup']}",
                   f"  Last successful backup : {_ts(b['last_success'])}",
                   f"  Last attempt           : {_ts(b['last_attempt'])}, {b['last_attempt_state']}"]
        elif sub == "flash" and words[2:3] == ["health"]:
            f = st["flash"]
            out = [f"  Bad blocks   : {f['bad_blocks']}", f"  Write errors : {f['write_errors']}",
                   f"  Free space   : {f['free_pct']}%"]
        elif sub == "process":
            name = words[2] if len(words) > 2 else ""
            p = st["processes"].get(name)
            if p is None:
                raise ShellError(f"Error: no such process '{name}'")
            out = [f"  Process : {name}", f"  State   : {p['state']}", f"  Since   : {_ts(p['since'])}"]
        elif sub == "current-configuration":
            out = [f"  {k.split('|')[0]:<22} {k.split('|')[1]:<16} {v}" for k, v in sorted(st["config"].items())]
        else:
            raise ShellError(f"Error: unrecognized command '{command.strip()}'")
        if include is not None:
            out = [l for l in out if include.search(l)]
        return "\n".join(out) + "\n"

    # ------------------------------------------------------------------ renderers
    def _overhead(self, ne: str, st: dict, port: str) -> list[str]:
        cfg = st["config"]
        if f"{port}|tx-sapi" in cfg:
            return [f"  Port                 : {port}",
                    f"  Transmitted SAPI     : {cfg[f'{port}|tx-sapi']:<24} Transmitted PT : {cfg[f'{port}|tx-pt']}"]
        if f"{port}|exp-sapi" not in cfg:
            raise ShellError(f"Error: port {port} does not exist or carries no OTU overhead")
        m = re.match(r"^(\w+)\.OTU\.line_from_(\w+)$", port)
        peer, tx = m.group(2), f"{m.group(2)}.OTU.line_to_{m.group(1)}"
        pc = self.state(peer)["config"]
        rx_sapi, rx_pt = pc[f"{tx}|tx-sapi"], pc[f"{tx}|tx-pt"]
        if port in st.get("unstable_rx", []):
            self._flip = not getattr(self, "_flip", False)
            rx_sapi = rx_sapi if self._flip else rx_sapi[::-1]
        return [f"  Port                 : {port:<24} TIM detection : enabled   TIM action : enabled",
                f"  Expected SAPI        : {cfg[f'{port}|exp-sapi']:<24} Expected PT   : {cfg[f'{port}|exp-pt']}",
                f"  Received SAPI        : {rx_sapi:<24} Received PT   : {rx_pt}"]

    @staticmethod
    def _window(words: list[str]) -> tuple[dict, datetime | None, datetime | None]:
        opts, i = {}, 0
        while i < len(words):
            if words[i] in ("resource", "from", "to", "last") and i + 1 < len(words):
                opts[words[i]] = words[i + 1]
                i += 2
            else:
                raise ShellError(f"Error: unexpected token '{words[i]}'")
        return opts, (_dt(opts["from"]) if "from" in opts else None), (_dt(opts["to"]) if "to" in opts else None)

    def _change_log(self, ne: str, words: list[str], now: datetime) -> list[str]:
        opts, t_from, t_to = self._window(words)
        all_ne = self.records("change_log", ne, now)
        rows = [r for r in all_ne if (not opts.get("resource") or r["resource"] == opts["resource"])]
        if "last" in opts:
            rows = rows[-int(opts["last"]):]
        else:
            rows = [r for r in rows if (t_from is None or _dt(r["t_event"]) >= t_from)
                    and (t_to is None or _dt(r["t_event"]) <= t_to)]
        out = []
        for r in rows:
            items = " ".join(f"{k}={v}" for k, v in sorted(r["payload"]["items"].items()))
            out.append(f"  Seq {r['seq']}  {_ts(r['t_event'])}  origin {r['payload']['origin']}  "
                       f"resource {r['resource']}  set {items}")
        if not out:
            out.append("  No records in the interval.")
        seqs = [r["seq"] for r in all_ne]
        if seqs:
            gaps = sum(1 for a, b in zip(seqs, seqs[1:]) if b != a + 1)
            out.append(f"  Log sequence on this element: {seqs[0]}..{seqs[-1]} "
                       f"({'contiguous' if gaps == 0 else f'{gaps} gap(s)'})")
        return out

    def _alarm_history(self, ne: str, st: dict, board: str, words: list[str], now: datetime) -> list[str]:
        """Alarms of a board that were raised or still active in the window."""
        _, t_from, t_to = self._window(words)
        out = []
        for r in self.records("alarm_history", ne, now, t_to=t_to, resource=board):
            clr = r["payload"].get("cleared")
            clr = clr if clr and _dt(clr) <= now else None            # not yet cleared when the session reads it
            if clr and t_from and _dt(clr) < t_from:
                continue
            out.append(f"  Raised {_ts(r['t_event'])}  Cleared {_ts(clr) if clr else '-':<19}  "
                       f"{r['payload']['name']}  info {r['payload'].get('info') or '-'}")
        since = st.get("alarm_history_from")
        return (out or ["  No records in the interval."]) + \
            [f"  Alarm history of {board} is kept since {_ts(since) if since else 'unknown'}"]

    def _logbuffer(self, ne: str, words: list[str], now: datetime) -> list[str]:
        _, t_from, t_to = self._window(words)
        rows = self.records("syslog", ne, now, t_from=t_from, t_to=t_to)
        return [f"  {_syslog_ts(r['t_event'])} {ne} {r['payload']['text']}" for r in rows]


class ControllerApi(_Plane):
    """The controller's own action log (what it did to an element, and on whose request)."""

    def actions(self, ne: str, t_from: str, t_to: str, at: str) -> list[dict]:
        rows = self.records("ctrl_action", ne, _dt(at), t_from=_dt(t_from), t_to=_dt(t_to))
        return [{"id": r["id"], "t": r["t_event"], "op": r["payload"]["op"], "job": r["payload"].get("job"),
                 "resource": r["payload"].get("resource"), "requested": r["payload"].get("requested"),
                 "rendered": r["payload"].get("rendered")} for r in rows]


class LakeFeeds(_Plane):
    """Feeds the data lake holds without asking a device: AAA sessions and controller job summaries."""

    def feed(self, store: str, at: str, *, ne: str | None = None, t_from: str | None = None) -> list[dict]:
        if store not in ("aaa", "ctrl_job"):
            raise ShellError(f"{store} is not a data-lake feed")
        return self.records(store, ne, _dt(at), t_from=_dt(t_from) if t_from else None, by_arrival=True)
