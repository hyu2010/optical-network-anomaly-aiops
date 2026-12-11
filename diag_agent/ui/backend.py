"""HTTP back end of the GUI (doc 10 §4): mounted on the Incident Server by `diag-agent serve`."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from .kg_view import KGView
from .steps import StepBuilder

STATIC = Path(__file__).resolve().parent / "static"


class UiBackend:
    def __init__(self, settings, service):
        self.settings = settings
        self.service = service
        self._lock = threading.Lock()
        self._sem = None

    @property
    def sem(self):
        if self._sem is None:
            from ..app import semantic_cached
            self._sem = semantic_cached(self.settings)
        return self._sem

    # ------------------------------------------------------------------ data
    def incidents(self) -> list[dict]:
        out = []
        for v in self.service.store.views():
            lead = v.get("leader") or {}
            out.append({"no": v["incident_no"], "name": v.get("name"), "status": v.get("status"),
                        "decision": v.get("decision"), "raw": v.get("raw_incident_id"),
                        "cause": f"{lead.get('mode')} @ {lead.get('location')}" if lead else None,
                        "p": lead.get("p"), "created_at": v.get("created_at")})
        return out

    def steps(self, no: str) -> dict | None:
        tree, _, _ = self.service.store.reasoning(no)
        view = self.service.store.view(no)
        if tree is None or view is None:
            return None
        out = StepBuilder(self.sem, tree, view, self.service.store.notifications(no)).build()
        out["notifications"] = [{"seq": n["seq"], "kind": n["kind"], "time": n["event_time"],
                                 "payload": n["payload"].get(self.service.mode) or n["payload"].get("extended")}
                                for n in self.service.store.notifications(no)]
        return out

    def catalogue(self) -> dict:
        """What can be run from the GUI: scenario files and the incidents of the frozen fixtures."""
        from ..environment.substrate.simulator_db import list_incidents
        root = self.settings.root
        scen = [{"id": f"scenario:{p.name}", "label": p.stem.replace("_", " "), "kind": "scenario"}
                for p in sorted((root / "tests" / "diag_agent" / "scenarios").glob("*.yaml"))]
        fx = []
        for db in sorted((root / "tests" / "diag_agent" / "fixtures").glob("*.db")):
            if db.name == "history.db":
                continue
            try:
                for r in list_incidents(str(db), suppressed=False):
                    fx.append({"id": f"fixture:{db.name}:{r['id']}", "label": f"{db.stem} #{r['id']}", "kind": "fixture"})
            except Exception:  # noqa: BLE001 - an unreadable fixture is simply not offered
                continue
        return {"scenarios": scen, "fixtures": fx, "llm_profile": self.settings.llm_profile_name}

    def run(self, what: str, *, use_llm: bool = False, unreachable: list[str] | None = None) -> dict[str, Any]:
        """Replay one incident into this server's store and return its incident number."""
        from ..app import Agent, RunOptions, load_scenario
        root = self.settings.root
        if what.startswith("scenario:"):
            sc = load_scenario(root / "tests" / "diag_agent" / "scenarios" / Path(what.split(":", 1)[1]).name)
            opts = RunOptions(db=sc["incident_db"], incident=int(sc["raw_incident_id"]), scenario=sc)
        elif what.startswith("fixture:"):
            _, db, inc = what.split(":")
            opts = RunOptions(db=str(root / "tests" / "diag_agent" / "fixtures" / Path(db).name), incident=int(inc))
        else:
            raise ValueError("unknown run target")
        if unreachable:
            opts.scenario = dict(opts.scenario, unreachable=unreachable)
        opts.no_llm = not use_llm
        opts.learn = False
        opts.cold = not bool(opts.scenario.get("episodic"))
        with self._lock:                                     # one replay at a time: the semantic store is shared
            agent = Agent(self.settings, opts, incidents=self.service)
            try:
                st = agent.run()
            finally:
                agent.close()
        c = (st.get("decision_info") or {}).get("committed")
        return {"incident_no": st.get("incident_no"), "decision": st.get("decision"),
                "committed": f"{c['mode']} @ {c['location']}" if c else None}

    # ------------------------------------------------------------------ routes
    def register(self, app: FastAPI) -> None:
        kg = lambda: KGView(self.sem)  # noqa: E731

        @app.get("/")
        def home():
            return RedirectResponse("/ui/")

        @app.get("/ui/")
        def index():
            return FileResponse(STATIC / "index.html")

        app.mount("/ui/static", StaticFiles(directory=str(STATIC)), name="ui-static")

        @app.get("/diag/v1/ui/incidents")
        def ui_incidents():
            return JSONResponse(self.incidents())

        @app.get("/diag/v1/ui/incidents/{no}/steps")
        def ui_steps(no: str):
            out = self.steps(no)
            if out is None:
                return JSONResponse({"error": f"no diagnosis stored for incident {no}"}, status_code=404)
            return JSONResponse(_jsonable(out))

        @app.get("/diag/v1/ui/catalogue")
        def ui_catalogue():
            return JSONResponse(self.catalogue())

        @app.post("/diag/v1/ui/run")
        def ui_run(body: dict):
            try:
                return JSONResponse(self.run(str(body.get("target", "")), use_llm=bool(body.get("llm")),
                                             unreachable=body.get("unreachable") or None))
            except Exception as e:  # noqa: BLE001 - reported to the GUI
                return JSONResponse({"error": f"{type(e).__name__}: {e}"}, status_code=400)

        @app.get("/diag/v1/kg/schema")
        def kg_schema():
            return JSONResponse(kg().schema())

        @app.get("/diag/v1/kg/node")
        def kg_node(id: str):
            v = kg()
            if not v.exists(id):
                return JSONResponse({"error": f"no node {id}"}, status_code=404)
            return JSONResponse(v.describe(id))

        @app.post("/diag/v1/kg/subgraph")
        def kg_subgraph(body: dict):
            return JSONResponse(kg().subgraph(set(body.get("ids") or [])))

        @app.get("/diag/v1/kg/search")
        def kg_search(q: str, limit: int = 30):
            v = kg()
            ql = q.lower()
            hits = []
            for s in set(self.sem.ds.subjects()):
                nid = v.node_id(s)
                if ql in nid.lower() and not nid.startswith("http") and not nid.startswith("N") and "intent/" not in nid:
                    hits.append(nid)
                    if len(hits) >= 400:
                        break
            hits.sort(key=lambda x: (len(x), x))
            return JSONResponse([v.brief(h) for h in hits[:limit]])


def _jsonable(x):
    if isinstance(x, set):
        return sorted(x)
    if isinstance(x, dict):
        return {k: _jsonable(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_jsonable(v) for v in x]
    return x
