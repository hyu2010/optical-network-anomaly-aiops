"""Non-physical fault (doc 08): a trace mismatch at C traced to a software defect on B.

The alarm cascade is the simulator's plain `config_mismatch`.  What differs
between the incidents of nonphysical.db is the cause planted in the
management plane, which the agent can reach only through acquisition
methods found by a walk over the knowledge graph.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from diag_agent.app import Agent, RunOptions, load_scenario
from diag_agent.harness.scorer import score
from diag_agent.render.tree import json_tree

HERE = Path(__file__).resolve().parent
SCENARIO = HERE / "scenarios" / "stale_restore_b.yaml"
DB = HERE / "fixtures" / "nonphysical.db"
EXPECTED = {61: ("SW_DB_BACKUP_STALL", "B.SCC"), 63: ("SCC_FLASH_FAULT", "B.SCC"), 65: ("AUTO_BACKUP_DISABLED", "B"),
            67: ("CFG_MANUAL_CHANGE", "B"), 69: ("CTRL_MISPROVISION", "B"), 71: ("CFG_MANUAL_CHANGE", "C"),
            73: ("SW_DB_BACKUP_STALL", "B.SCC")}


def _run(settings, tmp: Path, *, incident: int = 61, scenario: dict | None = None, learn: bool = False):
    sc = dict(load_scenario(SCENARIO), **(scenario or {}))
    sc["raw_incident_id"] = incident
    opts = RunOptions(db=sc["incident_db"], incident=incident, scenario=sc, no_llm=True, cold=True,
                      incidents_store=str(tmp / f"incidents-{incident}.sqlite"), validate="always", learn=learn)
    agent = Agent(settings, opts)
    return agent, agent.run()


@pytest.fixture(scope="module")
def run(settings, tmp_path_factory):
    agent, st = _run(settings, tmp_path_factory.mktemp("stale"))
    yield agent, st
    agent.close()


def _nodes(st, kind, **detail):
    return [n for n in st["tree"] if n["kind"] == kind and all(n["detail"].get(k) == v for k, v in detail.items())]


def test_b1_commits_the_root_cause_and_the_chain(run):
    agent, st = run
    c = st["decision_info"]["committed"]
    assert (c["mode"], c["location"]) == ("SW_DB_BACKUP_STALL", "B.SCC")
    assert [(x["mode"], x["location"], x["grade"]) for x in st["chain"]] == [
        ("CONFIG_MISMATCH", "C.OTU.line_from_B", "Manifestation"),
        ("OH_TX_WRONG", "B.OTU.line_to_C", "Manifestation"),
        ("CFG_REVERT_ON_RESET", "B", "Mechanism")]
    sc = score(agent.sem, st, str(DB), 61)
    assert sc["correct"] and sc["chain_correct"]
    assert all(r["component"] == "scorer" for r in sc["label_reads"])


def test_b2_every_generation_step_proposes_several_hypotheses(run):
    _, st = run
    refines = _nodes(st, "decision", decision="refine")
    assert len(refines) == 3
    for r in refines:
        assert len(r["detail"]["children"]) >= 3, r["label"]
    # after the first refinement no hypothesis holds the commit threshold: the alarms cannot say which end is wrong
    syn = next(n for n in st["tree"] if n["kind"] == "synthesis" and n["cycle"] == 2)
    assert max(v for k, v in syn["posterior"].items() if k != "NOTA") < 0.80


def test_b3_multi_step_acquisition_with_a_branching_method(run):
    agent, st = run
    acq = [o for o in st["obs_log"] if o["kind"] == "check" and o.get("acq")]
    before_commit = [o for o in acq if o["t_done"] <= st["decision_info"]["committed"]["t"] + 1e-6]
    assert len(before_commit) >= 6
    assert {o["target_ne"] for o in before_commit} >= {"B", "C"}
    log = agent.devices.access_log()
    assert log and all(e["command"].startswith("display ") for e in log if e["kind"] == "command")
    assert not [e for e in log if e["kind"] == "refused"]
    assert {e["ne"] for e in log if e["kind"] == "command"} == {"A", "B", "C", "D", "E", "F"}
    dbbk = next(o for o in acq if o["check_id"] == "CHK_DB_BACKUP_STATUS")
    steps = [(s["id"], s.get("branch")) for s in dbbk["steps"] if s.get("branch")]
    assert [s for s, _ in steps] == ["s1", "s2", "s3"]
    assert steps[-1][1].endswith("stalled-silent")
    assert all(s.get("step_node", "").startswith("kb:M_DBBK_CLI_") for s in dbbk["steps"] if s["id"].startswith("s") and s["id"] != "session")


def test_b4_generation_and_winnowing_alternate(run):
    _, st = run
    tree = st["tree"]
    order = [n for n in tree if n["kind"] in ("check", "synthesis") or (n["kind"] == "decision" and n["detail"].get("decision") == "refine")]
    order.sort(key=lambda n: (n["t_agent"], int(n["id"][1:])))
    checks = [n for n in tree if n["kind"] == "check"]
    for c in checks:                                   # every answer is winnowed before the next step is chosen
        later = [n for n in tree if n["kind"] == "synthesis" and int(n["id"][1:]) > int(c["id"][1:])]
        assert later, c["label"]
    # the root-cause hypotheses do not exist before the syslog answer that made them worth proposing
    syslog = next(o for o in st["obs_log"] if o.get("check_id") == "CHK_SYSLOG_SEARCH")
    root_hyp = next(n for n in tree if n["kind"] == "hypothesis" and "SW_DB_BACKUP_STALL" in n["label"])
    assert root_hyp["t_agent"] >= syslog["t_done"] - 1e-6
    assert order


def test_b5_red_herrings_are_weighed_and_then_refuted(run):
    _, st = run
    hyps = st["hypotheses"]
    ids = {h["mode"]: hid for hid, h in hyps.items()}
    r2 = _nodes(st, "decision", decision="refine", mode="OH_TX_WRONG")[0]
    assert r2["detail"]["split"]["CFG_MANUAL_CHANGE@B"] + r2["detail"]["split"]["CTRL_MISPROVISION@B"] >= 0.40
    post = st["ledger"]["post"]
    assert post[ids["CFG_MANUAL_CHANGE"]] < 0.01 and post[ids["CTRL_MISPROVISION"]] < 0.01
    assert not any(c.startswith("CHK_CTRL_ACTION_LOG") for c in st["budget"]["checks_done"])


def test_b6_no_commit_by_elimination(run):
    _, st = run
    hist = {h["cycle"]: h for h in st["ledger"]["history"]}
    by_check = {}
    for o in st["obs_log"]:
        if o["kind"] == "check":
            by_check[o["check_id"]] = o["t_done"]
    after = lambda cid: next(h for h in st["ledger"]["history"] if abs(h["t"] - by_check[cid]) < 1e-3)  # noqa: E731
    assert after("CHK_CHANGE_LOG")["p"] < 0.80          # the restore leads only because its rivals fell
    assert after("CHK_DB_BACKUP_STATUS")["p"] < 0.80    # the signature fits, but one element cannot name a release defect
    assert after("CHK_POPULATION")["p"] >= 0.80
    assert hist


def test_b7_absence_counts_only_where_the_log_is_complete(settings, tmp_path):
    agent, st = _run(settings, tmp_path, incident=73)
    agent.close()
    term = next(t for t in st["ledger"]["terms"] if t["name"].startswith("T_occ:CHK_CHANGE_LOG"))
    assert term.get("declined") or all(v == 0 for v in term["values"].values())
    assert (st["decision_info"]["committed"]["mode"], st["decision_info"]["committed"]["location"]) == EXPECTED[73]


def test_b8_budget(run):
    _, st = run
    assert st["decision"] == "commit"
    b = st["budget"]
    assert b["field_checks"] == 0 and b["checks"] <= 8 and b["refines"] == 3
    assert st["decision_info"]["committed"]["t"] <= 720


def test_b9_notifications_report_the_cause_at_each_grade(run):
    agent, st = run
    notes = agent.incidents.store.notifications(st["incident_no"])
    kinds = [n["kind"] for n in notes]
    assert kinds[0] == "raised" and kinds[-1] == "cleared"
    names = []
    for n in notes:
        if n["kind"] != "updated":
            continue
        body = n["payload"]["extended"]["ietf-incident:incident-notification"]
        pc = body.get("probable-causes", {}).get("probable-cause", [])
        names.append(sorted(c["cause-name"].split(":")[1] for c in pc))
        ev = {(e["type"], e["event-id"]) for e in body.get("events", {}).get("event", [])}
        for pe in body.get("probable-events", {}).get("probable-event", []):
            assert (pe["type"], pe["event-id"]) in ev
    assert ["overhead-transmit-mismatch"] in names
    assert any("software-defect" in x and "overhead-transmit-mismatch" in x for x in names)
    decisions = [n["payload"]["extended"]["ietf-incident:incident-notification"]
                 ["diag-agent-incident-ext:diagnosis-summary"]["decision"] for n in notes if n["kind"] == "updated"]
    assert "refining" in decisions and decisions[-1] == "committed"
    keys = {(n["payload"]["extended"]["ietf-incident:incident-notification"][k]) for n in notes if n["kind"] != "task"
            for k in ("name",)}
    assert len(keys) == 1
    final = agent.incidents.store.view(st["incident_no"])
    assert "Now:" in final["resolve_advice"] and "Exposure:" in final["resolve_advice"] and "D" in final["resolve_advice"]


def test_b10_leakage(run):
    agent, st = run
    assert not [e for e in agent.substrate.access_log() if e["table"].startswith("mgmt_")]
    assert agent.labels.access_log() == []            # no field check: the oracle never read a label
    for e in agent.devices.access_log():
        assert e["component"] == "device_access"
        assert e["at"] <= agent.binder.iso(st["clock"])


def test_b11_no_secret_and_no_raw_output_in_payloads(run):
    agent, st = run
    blob = json.dumps(agent.incidents.store.notifications(st["incident_no"]))
    assert "vault:" not in blob and "display " not in blob
    assert "vault:" not in json.dumps(st["hypotheses"]) and "vault:" not in json.dumps(st["ledger"])


def test_b12_determinism(run, settings, tmp_path):
    _, st = run
    agent2, st2 = _run(settings, tmp_path)
    agent2.close()
    assert json_tree(st["tree"]) == json_tree(st2["tree"])
    assert st["ledger"]["history"] == st2["ledger"]["history"]


@pytest.mark.slow
@pytest.mark.parametrize("incident", sorted(EXPECTED))
def test_variants_commit_the_planted_cause(settings, tmp_path, incident):
    agent, st = _run(settings, tmp_path, incident=incident)
    sc = score(agent.sem, st, str(DB), incident)
    agent.close()
    c = st["decision_info"]["committed"]
    assert (c["mode"], c["location"]) == EXPECTED[incident]
    assert sc["correct"] and sc["chain_correct"]


def test_unreachable_far_end_answers_at_the_grade_reached(settings, tmp_path):
    agent, st = _run(settings, tmp_path, scenario={"unreachable": ["B"]})
    sc = score(agent.sem, st, str(DB), 61)
    agent.close()
    c = st["decision_info"]["committed"]
    assert (c["mode"], c["location"]) == ("OH_TX_WRONG", "B.OTU.line_to_C")
    assert st["hypotheses"][c["hid"]]["undetermined"]
    assert sc["partial"] and not sc["correct"]
    assert _nodes(st, "decision", decision="collapse")


def test_population_not_reachable_stops_at_the_mechanism(settings, tmp_path):
    agent, st = _run(settings, tmp_path, scenario={"unreachable": ["D"]})
    agent.close()
    c = st["decision_info"]["committed"]
    assert (c["mode"], c["location"]) == ("CFG_REVERT_ON_RESET", "B")
    pop = next(t for t in st["ledger"]["terms"] if t["name"].startswith("T_pop"))
    assert pop["declined"]


def test_without_a_management_plane_the_class_is_committed(settings, tmp_path):
    agent, st = _run(settings, tmp_path, scenario={"device_access": False})
    agent.close()
    c = st["decision_info"]["committed"]
    assert (c["mode"], c["location"]) == ("CONFIG_MISMATCH", "C.OTU.line_from_B")
    assert not st["chain"] and st["budget"]["checks"] == 0


def test_kg_walk_reaches_the_method(sem):
    """The acquisition walk is a walk over the graph, not a lookup table in code."""
    rows = sem.sparql("""SELECT ?m WHERE { kb:CHK_DB_BACKUP_STATUS dx:observes ?o . ?o dx:acquiredBy ?meth .
                         ?meth dx:methodId ?m ; dx:appliesToType ?t . ?ne optx:yangId "B" ; optx:hasType ?t }""")
    assert [r["m"] for r in rows] == ["M-DBBK-CLI"]
    steps = sem.sparql("""SELECT ?id ?ans WHERE { kb:M_DBBK_CLI dx:hasStep ?s . ?s dx:stepId ?id ; dx:onOutcome ?o .
                          OPTIONAL { ?o dx:givesAnswer ?ans } }""")
    assert {r["id"] for r in steps} == {"s1", "s2", "s3"}
    assert {"disabled", "storage-fault", "stalled-silent"} <= {r["ans"] for r in steps if r.get("ans")}
    assert not sem.sparql("SELECT ?x WHERE { ?x a optx:AlarmInstance }")       # Option C: no occurrence in the map
    assert sem.intent("B.OTU.line_to_C", "tx-sapi", "2026-12-01T00:00:00Z")["value"] != \
        sem.intent("B.OTU.line_to_C", "tx-sapi", "2026-12-10T09:30:00Z")["value"]


@pytest.mark.parametrize("incident, job", [(61, "job-8841 (kind: audit)"), (69, "job-8841 (kind: template-apply)")])
def test_refiner_prompt_keeps_findings_apart_from_context(settings, tmp_path, monkeypatch, incident, job):
    """The refiner is told what was measured, what merely happened nearby, and what nobody has checked yet."""
    from diag_agent.procedural_memory.reasoning.lines import llm_refiner
    prompts = []

    class Stub:
        def available(self, role):
            return True

        def chat(self, role, messages, **kw):
            prompts.append(messages[0]["content"])
            return {"content": '{"candidates": [], "nota": 1.0}'}

    orig = llm_refiner.run
    monkeypatch.setattr(llm_refiner, "run", lambda sem, llm, *a: orig(sem, Stub(), *a))
    agent, _ = _run(settings, tmp_path, incident=incident)
    agent.close()
    assert "{" not in prompts[1].split("Rules:")[0]              # every slot is filled
    findings, rest = prompts[1].split("Findings (")[1].split("Context (")
    context, unchecked = rest.split("Rules:")[0].split("Not checked yet")
    assert "CHK_OH_READ(B.OTU.line_to_C): tx-differs" in findings
    assert "session of" not in findings and "job-8841" not in findings
    assert "session of noc-ops2 on B" in context and job in context and "CHK_" not in context
    assert "CHK_CHANGE_LOG(B.OTU.line_to_C)" in unchecked and "CHK_SYSLOG_SEARCH(B)" in unchecked
    assert "CHK_OH_READ" not in unchecked
