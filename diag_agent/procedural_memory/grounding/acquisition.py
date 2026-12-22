"""Acquisition: from a check to evidence (doc 09 §5).

How to obtain an observable is not coded per check.  It is found by a walk
over the knowledge graph and then carried out by a tool:

  the walk    target --NE_OF--> element --hasType--> equipment type
              element --reachableVia--> management endpoint
              check --observes--> observable --acquiredBy--> method
              method --appliesToType--> equipment type
              method --validFromRelease--> release  (qualifier)
  the tool    `MethodExecutor` runs the method's script (a versioned file in
              procedural memory) through `DeviceAccess`, parses the output,
              classifies the answer against the map, and hands every record
              it read to the `OccurrenceBinder`.

The graph holds what a planner must weigh (which method, on what, at what
cost and risk).  The script holds what only an executor needs (commands,
parse rules).  Neither copies the other.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

from ...environment.mgmt.device_access import CommandRefused, DeviceUnreachable
from .classify import CLASSIFIERS
from .parsers import PARSERS

SCRIPTS_ROOT = Path(__file__).resolve().parent
OPS = {"eq": lambda a, b: a == b, "ne": lambda a, b: a != b,
       "gt": lambda a, b: (a or 0) > b, "ge": lambda a, b: (a or 0) >= b,
       "lt": lambda a, b: a is not None and a < b, "le": lambda a, b: a is not None and a <= b}


def _sec(iso: str) -> str:
    return iso[:19] + "Z"


class Acquisition:
    """Concrete executor of acquisition checks (`answersWith "acq"`)."""

    def __init__(self, sem, devices, binder):
        self.sem, self.devices, self.binder = sem, devices, binder
        self.releases: dict[str, str] = {}          # NE facts: release as READ from the device
        self._scripts: dict[str, dict] = {}

    # ------------------------------------------------------------------ the acquisition walk
    def walk(self, check_id: str, target: str) -> dict | None:
        """Walk from (check, target) to the method that can answer it.  Returns None if no method applies."""
        sem = self.sem
        chk = sem.checks().get(check_id)
        if not chk or not chk.get("observes"):
            return None
        nes = sem.role_walk("NE_OF", target)
        if not nes:
            return None
        ne = nes[0]
        obs = sem.observables()[chk["observes"]]
        edges = [{"s": f"kb:{check_id}", "p": "dx:observes", "o": f"kb:{obs['node']}"},
                 {"s": target, "p": "kb:NE_OF", "o": ne}] if target != ne else \
                [{"s": f"kb:{check_id}", "p": "dx:observes", "o": f"kb:{obs['node']}"}]
        for mnode in obs["methods"]:
            m = sem.methods()[mnode]
            system = ne
            if m["applies_to"] != sem.equipment_type(ne):
                system = sem.manager_of(ne)
                if not system or m["applies_to"] != sem.equipment_type(system):
                    continue
                edges.append({"s": system, "p": "optx:manages", "o": ne})
            ep = sem.endpoint(system)
            if ep is None:
                continue
            rel = self.releases.get(system) or sem.claimed_release(system)
            if rel and m["valid_from"] and not sem.release_at_least(rel, m["valid_from"]):
                continue
            edges += [{"s": system, "p": "optx:hasType", "o": f"kb:{m['applies_to']}"},
                      {"s": system, "p": "optx:reachableVia", "o": ep["node"]},
                      {"s": f"kb:{obs['node']}", "p": "dx:acquiredBy", "o": f"kb:{mnode}"},
                      {"s": f"kb:{mnode}", "p": "dx:appliesToType", "o": f"kb:{m['applies_to']}"}]
            return {"check": check_id, "target": target, "ne": ne, "system": system, "observable": obs["id"],
                    "method": m, "endpoint": ep, "release": rel,
                    "release_source": "device" if system in self.releases else ("map" if rel else None), "edges": edges}
        return None

    def available(self, check_id: str, target: str) -> bool:
        if not self.devices.available():
            return False
        w = self.walk(check_id, target)
        return bool(w) and (w["system"] != w["ne"] or self.devices.reachable(w["ne"]))

    # ------------------------------------------------------------------ scripts
    def script(self, method: dict) -> dict:
        ref = method["script"]
        if ref not in self._scripts:
            self._scripts[ref] = yaml.safe_load((SCRIPTS_ROOT / ref).read_text())
        return self._scripts[ref]

    @staticmethod
    def _subst(template: str, env: dict) -> str:
        def rep(m):
            cur: Any = env
            for part in m.group(1).split("."):
                cur = cur.get(part) if isinstance(cur, dict) else None
            return "" if cur is None else str(cur)
        return re.sub(r"\{([\w.]+)\}", rep, template)

    @staticmethod
    def _holds(when: list | None, env: dict) -> bool:
        for path, op, value in when or []:
            cur: Any = env
            for part in str(path).split("."):
                cur = cur.get(part) if isinstance(cur, dict) else None
            if not OPS[op](cur, value):
                return False
        return True

    def _session(self, ne: str, t_iso: str, cred: str, trace: list[dict]) -> None:
        """Open a session: read the release once per element (NE facts)."""
        if ne in self.releases:
            return
        out = self.devices.run(ne, "display version", t_iso, credentials_ref=cred)
        rel = PARSERS["version"](out, {})["release"]
        if rel:
            self.releases[ne] = rel
        trace.append({"id": "session", "ne": ne, "command": "display version", "output": out.strip(),
                      "fields": {"release": rel}, "note": "session opened; release read from the device"})

    def _run_step(self, st: dict, ne: str, env: dict, pctx: dict, cred: str) -> tuple[dict, list[dict]]:
        fields: dict[str, Any] = {}
        io = []
        cmds = st["run"] if isinstance(st.get("run"), list) else [st["run"]]
        parsers = st["parse"] if isinstance(st.get("parse"), list) else [st["parse"]]
        for cmd, pn in zip(cmds, parsers):
            c = self._subst(cmd, env)
            out = self.devices.run(ne, c, pctx["t_iso"], credentials_ref=cred)
            f = PARSERS[pn](out, pctx)
            fields.update(f)
            io.append({"command": c, "output": out.rstrip()})
        return fields, io

    # ------------------------------------------------------------------ run
    def run(self, check_id: str, target: str, t_start: float, t_done: float, case: dict) -> dict:
        """Run the method for (check, target).  `case` carries the onset window, the resource the
        leading hypothesis is about, and facts read earlier in the case (e.g. the backup date)."""
        w = self.walk(check_id, target)
        chk = self.sem.checks()[check_id]
        t_iso = _sec(self.binder.iso(t_done))
        obs: dict[str, Any] = {"acq": True, "walk": w["edges"] if w else [], "steps": [], "occurrences": [],
                               "answer": {"class": "unavailable", "detail": "no acquisition method applies", "attrs": {}}}
        if w is None:
            return obs
        m, ne, cred = w["method"], w["ne"], w["endpoint"]["credentials_ref"]
        sc = self.script(m)
        onset_lo, onset_hi = case["onset"]
        env: dict[str, Any] = {"target": target, "ne": ne,
                               "t_from": _sec(self.binder.iso(onset_lo - chk["window_s"])),
                               "t_to": _sec(self.binder.iso(onset_hi + 10.0))}
        pctx = {"sem": self.sem, "t_iso": t_iso}
        cctx = {"t_iso": t_iso, "ne": ne, "t_from": env["t_from"], "t_to": env["t_to"], "about": case.get("about"),
                "facts": case.get("facts") or {}, "answers": sc.get("answers") or []}
        trace: list[dict] = []
        steps: dict[str, dict] = {}
        obs.update(method=m["id"], method_node=m["node"], script=f"{m['script']}@v{m['script_version']}",
                   target_ne=ne, system=w["system"], observable=w["observable"], protocol=m["protocol"])
        try:
            if m["protocol"] == "ssh":
                self._session(ne, t_iso, cred, trace)
                rel = self.releases.get(ne)
                if rel and m["valid_from"] and not self.sem.release_at_least(rel, m["valid_from"]):
                    obs["answer"] = {"class": "unavailable", "attrs": {"release": rel},
                                     "detail": f"{m['id']} is not valid for release {rel}"}
                    obs["steps"] = trace
                    return obs
            if sc.get("foreach") == "network-elements":
                per_ne: dict[str, dict] = {}
                for other in self.sem.resources_of_kind("ne"):
                    per_ne[other] = {}
                    try:
                        self._session(other, t_iso, self.sem.endpoint(other)["credentials_ref"], trace)
                        for st in sc["steps"]:
                            f, io = self._run_step(st, other, env, pctx, cred)
                            per_ne[other][st["id"]] = f
                            trace += [{"id": st["id"], "ne": other, **x, "fields": f} for x in io]
                    except DeviceUnreachable as e:
                        per_ne[other]["error"] = str(e)
                        trace.append({"id": "session", "ne": other, "command": "(connect)", "output": str(e), "fields": {}})
                cctx["per_ne"] = per_ne
            elif isinstance(sc["steps"], dict):                       # branching method: walk its steps
                sid, answer = sc["start"], None
                while sid and answer is None:
                    st = sc["steps"][sid]
                    f, io = self._run_step(st, ne, dict(env, **steps), pctx, cred)
                    steps[sid] = f
                    branch = next(b for b in st["branches"] if self._holds(b.get("when"), steps))
                    taken = (" and ".join(f"{a} {op} {b}" for a, op, b in branch["when"])) if branch.get("when") else "otherwise"
                    nxt = branch.get("next")
                    answer = branch.get("answer")
                    trace += [{"id": sid, "ne": ne, **x, "fields": f, "step_node": f"kb:{m['node']}_{sid}",
                               "branch": f"{taken} → {nxt or answer}"} for x in io[-1:]] if len(io) == 1 else \
                             [{"id": sid, "ne": ne, **x, "fields": f if i == len(io) - 1 else {},
                               "step_node": f"kb:{m['node']}_{sid}",
                               "branch": f"{taken} → {nxt or answer}" if i == len(io) - 1 else None}
                              for i, x in enumerate(io)]
                    sid = nxt
                cctx["answer"] = answer
            else:                                                     # linear method
                for st in sc["steps"]:
                    if "wait_s" in st:
                        trace.append({"id": st["id"], "ne": ne, "command": f"(wait {st['wait_s']} s)", "output": "", "fields": {}})
                        continue
                    if st.get("api") == "actions":
                        rows = self.devices.controller_actions(ne, env["t_from"], env["t_to"], t_iso, credentials_ref=cred)
                        f = PARSERS[st["parse"]](rows, pctx)
                        io = [{"command": f"GET /actions?ne={ne}&from={env['t_from']}&to={env['t_to']}",
                               "output": "\n".join(f"{r['t']} {r['op']} {r.get('job') or ''} {r.get('resource') or ''}" for r in rows)}]
                    else:
                        f, io = self._run_step(st, ne, env, pctx, cred)
                    steps[st["id"]] = f
                    trace += [{"id": st["id"], "ne": ne, **x, "fields": f} for x in io]
        except DeviceUnreachable as e:
            obs["answer"] = {"class": "unavailable", "detail": str(e), "attrs": {}}
            obs["steps"] = trace
            return obs
        except CommandRefused as e:
            obs["answer"] = {"class": "refused", "detail": str(e), "attrs": {}}
            obs["steps"] = trace
            return obs
        ans = CLASSIFIERS[sc["classify"] if "classify" in sc else "db_backup"](self.sem, target, steps, cctx)
        ans.setdefault("attrs", {})
        obs["answer"] = ans
        obs["steps"] = trace
        obs["facts"] = {"releases": dict(self.releases)}
        obs["occurrences"] = self._bind(w, target, ne, t_iso, steps, ans)
        return obs

    # ------------------------------------------------------------------ binding (Option C)
    def _bind(self, w: dict, target: str, ne: str, t_iso: str, steps: dict, ans: dict) -> list[dict]:
        b, out = self.binder, []
        via = w["method"]["id"]
        for f in steps.values():
            for r in f.get("records", []) if isinstance(f, dict) else []:
                out.append(b.bind("config-change", f"chg:{ne}:{r['seq']}", entity=r["resource"], type_id="CONFIG_COMMIT",
                                  t_event=r["time"], attrs={"origin": r["origin"], "items": r["items"]}, via=via))
            for e in f.get("events", []) if isinstance(f, dict) else []:
                if e["type"]:
                    ent = e["attrs"].get("port") or ne
                    out.append(b.bind("log-event", f"log:{ne}:{e['time']}:{e['type']}", entity=ent, type_id=e["type"],
                                      t_event=e["time"], attrs=e["attrs"], via=via))
            for a in f.get("actions", []) if isinstance(f, dict) else []:
                out.append(b.bind("controller-action", f"act:{w['system']}:{a['id']}", entity=ne,
                                  type_id="EDIT_CONFIG" if a["op"] == "edit-config" else "GET_CONFIG",
                                  t_event=a["time"], attrs={k: a[k] for k in ("op", "job", "resource")}, via=via))
        seen, uniq = set(), []
        for o in out:
            if o["occ_id"] not in seen:
                seen.add(o["occ_id"])
                uniq.append(o)
        uniq.append(b.bind("device-reading", f"read:{w['observable']}:{target}@{t_iso}", entity=target,
                           type_id=w["observable"], t_event=t_iso, attrs={"class": ans["class"]}, via=via))
        return uniq
