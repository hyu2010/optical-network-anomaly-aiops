"""The occurrence binder (doc 09 §3): Option C of "Entities, Attributes and
the Walks of Diagnosis".

The knowledge graph is a map of resources, types and documentation.  What
the network *reports* — alarms, PPE traces, log events, change records,
sessions, controller jobs, device readings — is not in the map.  Those
occurrences stay in their stores, and this component binds each one to the
map when a question is asked:

    occurrence = record identity + kind + type (a map entity)
                 + entity it concerns (a map entity, at its grain) + times

From there every walk runs over the map: from the entity along its
relations, and from the type to the documentation.

The binder is built so that a later move to Option B (occurrences as
entities of the map, mapped virtually) changes only where the binding is
made:
  * identities are the stores' own record identifiers (`recordIdForm` of the
    occurrence kind), never invented per case;
  * there is ONE binder, shared by every tool, so no tool re-implements it;
  * every read names an entity (or scope) and a time window, and nothing
    after the agent clock is returned;
  * a record that resolves to no entity of the map is kept and reported: it
    is evidence in itself;
  * durable results are written back at closure and cite these identities.
"""

from __future__ import annotations

from typing import Any

from ..substrate.clock import iso_at, seconds_between


class OccurrenceBinder:
    def __init__(self, sem, substrate, devices, created_at: str):
        self.sem = sem
        self.substrate = substrate
        self.devices = devices
        self.created_at = created_at
        self.unresolved: list[dict] = []
        self._kinds = sem.occurrence_kinds()

    # ------------------------------------------------------------------ helpers
    def t_s(self, iso: str) -> float:
        return round(seconds_between(self.created_at, iso), 3)

    def iso(self, t_s: float) -> str:
        return iso_at(self.created_at, t_s)

    def _resolve(self, occ: dict) -> dict:
        ent = occ.get("entity") or ""
        occ["resolved"] = bool(ent) and self.sem.exists(ent)
        if not occ["resolved"] and occ["occ_id"] not in {u["occ_id"] for u in self.unresolved}:
            self.unresolved.append({"occ_id": occ["occ_id"], "kind": occ["occ_kind"], "entity": ent})
        return occ

    def bind(self, kind: str, record_id: str, *, entity: str, type_id: str, t_event: str, attrs: dict | None = None,
             via: str = "", t_arrival: str | None = None) -> dict:
        """Bind one record of an on-demand store (a log line, a change record, a device reading)."""
        return self._resolve({"occ_id": record_id, "occ_kind": kind, "type": type_id, "entity": entity,
                              "t_event": t_event, "t_arrival": t_arrival or t_event, "t_s": self.t_s(t_event),
                              "attrs": attrs or {}, "via": via})

    # ------------------------------------------------------------------ the data lake (streamed kinds)
    def _alarm(self, a: dict) -> dict:
        a = dict(a)
        a["occ_kind"] = "alarm"
        a["occ_id"] = a["event_id"]
        a["entity"] = a.get("port") or a.get("board") or a.get("ne") or ""
        a["resolved"] = bool(a["entity"]) and self.sem.exists(a["entity"])
        if not a["resolved"]:
            self._resolve(a)
        return a

    def alarms_until(self, t_s: float) -> list[dict]:
        return [self._alarm(a) for a in self.substrate.alarms_until(t_s)]

    def first_alarm_time(self) -> float | None:
        return self.substrate.first_alarm_time()

    def audit(self, **kw) -> list[dict]:
        return [self._alarm(a) for a in self.substrate.audit(**kw)]

    def ppe_traces_until(self, t_s: float) -> list[dict]:
        return self.substrate.ppe_traces_until(t_s)

    def ppe_trace(self, och: str, t_s: float) -> dict | None:
        return self.substrate.ppe_trace(och, t_s)

    def context(self, t_s: float, *, window_s: float, onset_s: float, scope_nes: list[str]) -> list[dict]:
        """Sessions and controller jobs in the change window before onset, bound to their element."""
        if not self.devices.available():
            return []
        t_from = self.iso(onset_s - window_s)
        out = []
        for store, kind, etype in (("aaa", "session", "SESSION"), ("ctrl_job", "controller-job", "JOB")):
            prefix = "aaa" if store == "aaa" else "job"
            for r in self.devices.lake(store, self.iso(t_s), t_from=t_from):
                if self.t_s(r["t_event"]) > onset_s + 1.0:
                    continue
                o = self.bind(kind, f"{prefix}-{self.substrate.incident_id}-{r['id']}", entity=r["ne"], type_id=etype,
                              t_event=r["t_event"], t_arrival=r["t_arrival"], attrs=dict(r["payload"]), via="lake")
                o["in_scope"] = r["ne"] in scope_nes
                out.append(o)
        out.sort(key=lambda o: (o["t_s"], o["occ_id"]))
        return out

    # ------------------------------------------------------------------ description (for the GUI and the docs)
    def describe(self) -> list[dict[str, Any]]:
        return [dict(k, mode="C: bound by the application") for k in self._kinds.values()]
