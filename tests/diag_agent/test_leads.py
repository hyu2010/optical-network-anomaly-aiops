"""Testing a lead with a read-only check (doc 11): the rules, the mocked alarm history and the approval."""

import importlib
import json
import sqlite3
import sys
from types import SimpleNamespace

import pytest
from rdflib import Graph

from diag_agent import cli
from diag_agent.app import build_semantic, settings_from
from diag_agent.incident_server.store import IncidentStore
from diag_agent.procedural_memory.decision_procedure.nodes import Nodes, gather
from diag_agent.procedural_memory.grounding.classify import alarm_history as classify
from diag_agent.procedural_memory.grounding.parsers import PARSERS
from diag_agent.procedural_memory.reasoning import leads

sys.path.insert(0, str(cli.REPO_ROOT / "simulator"))          # the outer simulator/ folder is not a package
sys.modules.pop("simulator", None)
SCHEMA = importlib.import_module("simulator.mgmt_plane").SCHEMA
NeShell = importlib.import_module("simulator.ne_shell").NeShell

W0, FAILED, W1 = "2026-12-15T09:25:00Z", "2026-12-15T09:29:52Z", "2026-12-15T09:30:10Z"
LEAD = {"n": 1, "cause": 'The "widget" alarm.', "quote": "WIDGET_BAD_7", "line": "XYZ: alarm WIDGET_BAD_7", "ne": "B", "time": FAILED,
        "inferred": "", "confirm": "", "condition": "hardware-alarm", "resource": "B.SCC"}


def _answer(*rows, since="2025-01-01T00:00:00Z"):
    return classify(None, "B.SCC", {"h1": {"alarms": [dict(zip(("raised", "cleared", "name", "info"), r)) for r in rows],
                                           "since": since}}, {"t_from": W0, "t_to": W1})


HIT = ("2026-12-15T09:29:15Z", None, "HW_FAULT", "WIDGET_BAD_7")
OTHER = ("2026-12-15T09:28:00Z", None, "ETH_LOS", "MGMT_PORT_2")


@pytest.mark.parametrize("answer, line, want", [
    (_answer(OTHER, HIT), LEAD["line"], "supported"),
    (_answer(OTHER), LEAD["line"], "refuted"),
    (_answer(), LEAD["line"], "refuted"),
    (_answer(OTHER, since="2026-12-15T09:28:00Z"), LEAD["line"], "inconclusive"),               # history too short
    (_answer(OTHER, since=None), LEAD["line"], "inconclusive"),
    (_answer(("2026-07-01T00:00:00Z",) + HIT[1:]), LEAD["line"], "inconclusive"),                # there for months
    (_answer(("2026-12-15T09:29:58Z",) + HIT[1:]), LEAD["line"], "inconclusive"),                # after the failure
    (_answer(HIT), "XYZ: driver error 0x1", "inconclusive"),                                     # names no alarm
    ({"class": "unavailable", "detail": "no route", "attrs": {}}, LEAD["line"], "inconclusive"),
])
def test_status_of_a_lead(answer, line, want):
    assert leads.weigh(dict(LEAD, line=line), answer, FAILED)[0] == want


def test_one_check_never_reaches_the_commit_threshold():
    assert leads.share("inconclusive") == leads.START_SHARE
    assert leads.share("refuted") < 0.01 < leads.START_SHARE < leads.share("supported") < 0.80


def _match(chk, **lead):
    return leads.match(SimpleNamespace(checks=lambda: {"CHK_BOARD_ALARM_HISTORY": chk}), dict(LEAD, **lead))


def test_only_a_harmless_remote_check_may_test_a_lead():
    ok = {"remote": True, "interrupting": False}
    assert _match(ok) == ("CHK_BOARD_ALARM_HISTORY", "B.SCC")
    assert _match(dict(ok, interrupting=True)) is None and _match(dict(ok, remote=False)) is None
    assert _match(ok, condition="other") is None and _match(ok, resource=None) is None


def test_the_knowledge_graph_holds_the_check(tmp_path):
    sem = build_semantic(settings_from(**{"memory.semantic.path": str(tmp_path / "semantic.trig")}))
    assert leads.match(sem, LEAD) and sem.checks()["CHK_BOARD_ALARM_HISTORY"]["term_kind"] == "lead"


def test_mocked_alarm_history(tmp_path):
    db = str(tmp_path / "m.db")
    con = sqlite3.connect(db)
    con.executescript(SCHEMA)
    con.execute("INSERT INTO mgmt_ne_state VALUES (1, 'B', ?)", (json.dumps({"alarm_history_from": "2026-01-01T00:00:00Z"}),))
    for t, cleared, info in ((HIT[0], None, "WIDGET_BAD_7"), ("2026-12-15T08:00:00Z", "2026-12-15T08:10:00Z", "GONE_BEFORE"),
                             ("2026-12-15T09:26:00Z", "2026-12-15T09:27:00Z", "GONE_SINCE"),
                             ("2026-12-15T09:50:00Z", None, "LATER_ON")):
        con.execute("INSERT INTO mgmt_records (incident_id, store, ne, resource, t_event, t_arrival, rtype, payload) "
                    "VALUES (1, 'alarm_history', 'B', 'B.SCC', ?, ?, 'BOARD_ALARM', ?)",
                    (t, t, json.dumps({"name": "HW_FAULT", "info": info, "cleared": cleared})))
    con.commit()
    con.close()

    def read(board):
        return PARSERS["alarm_history"](NeShell(db, 1).run("B", f"display alarm history board {board} from {W0} to {W1}",
                                                           "2026-12-15T09:40:00Z"), {})
    f = read("B.SCC")
    assert [a["info"] for a in f["alarms"]] == ["GONE_SINCE", "WIDGET_BAD_7"] and f["since"] == "2026-01-01T00:00:00Z"
    assert f["alarms"][0]["cleared"] == "2026-12-15T09:27:00Z" and f["alarms"][1]["cleared"] is None
    assert read("B.OTU")["alarms"] == []


class FakeLLM:
    def available(self, role):
        return True

    def chat(self, role, messages, **kw):
        c = {"line": 1, "quote": "WIDGET_BAD_7", "cause": "A widget alarm.", "condition": "hardware-alarm", "resource": "B.SCC"}
        return {"content": json.dumps({"causes": [c, dict(c, condition="other", cause="Something else.")]}),
                "usage": {"input": 1, "output": 1}}


def test_a_lead_is_tested_and_leaves_the_committed_answer_alone():
    chk = {"remote": True, "interrupting": False, "minutes": 1, "term_kind": "lead"}
    ran = []

    def run(cid, tgt, t, case=None):
        ran.append((cid, tgt))
        return {"kind": "check", "acq": True, "check_id": cid, "target": tgt, "t_done": t + 60, "answer": _answer(HIT)}
    n = object.__new__(Nodes)
    n.d = SimpleNamespace(cfg={"interpreter": {"enabled": True}, "advisor": {"max_checks": 12}}, llm=FakeLLM(), incidents=None,
                          writer=None, dispatcher=SimpleNamespace(run=run),
                          sem=SimpleNamespace(mode=lambda m: {"label": m, "expects": []}, checks=lambda: {"CHK_BOARD_ALARM_HISTORY": chk},
                                              resources_of_kind=lambda k: ["A.SCC", "B.SCC"], hosting_ne=lambda b: b[0]))
    n._acq_available = lambda: lambda c, t: True
    ev = {"ne": "B", "time": FAILED, "text": LEAD["line"], "type": None}
    log = {"kind": "check", "acq": True, "check_id": "CHK_LOG", "target": "B", "answer": {"class": "x", "detail": "y", "attrs": {}},
           "steps": [{"fields": {"events": [ev]}}]}
    committed = {"key": "K", "mode": "M", "location": "B", "p": 0.99}
    state = {"decision_info": {"committed": committed}, "obs_log": [log], "clock": 100.0, "frame": {"onset": [0, 0]},
             "tree": [{"id": "n1", "kind": "root", "parent": None, "label": "", "detail": {}}]}
    out = n.confirm_lead(state)
    assert [x["status"] for x in out["incident"]["leads"]] == ["supported", "unchecked"]
    assert ran == [("CHK_BOARD_ALARM_HISTORY", "B.SCC")] and out["clock"] == 160.0 and out["budget"]["checks"] == 1
    assert not {"ledger", "hypotheses", "decision", "decision_info"} & set(out)
    # the check is no evidence for the main ledger, and the step does not run twice for the same answer
    assert [o["check_id"] for o in gather({"obs_log": [log] + out["obs_log"]})["acq_obs"]] == ["CHK_LOG"]
    assert n.confirm_lead(dict(state, incident=out["incident"])) == {}


def test_a_person_approves_or_rejects(tmp_path, capsys):
    db = str(tmp_path / "i.sqlite")
    st = IncidentStore(db)
    st.save_view({"incident_no": "1001", "name": "x", "leader": {"mode": "UPG_HOST_SERVICE_FAIL"}, "leads": [
        dict(LEAD, status="supported", why="raised before", check="C"), dict(LEAD, n=2, status="refuted", why="no record")]})

    def lead(*a):
        return cli.main(["lead", *a, "--store", db])
    assert lead("approve", "1001", "1") == 1                                      # nobody named
    assert lead("approve", "1001", "2", "--by", "ops") == 1                       # not supported
    assert lead("reject", "1001", "2", "--by", "ops", "--reason", "noise") == 0
    assert lead("approve", "1001", "1", "--by", "ops", "--out", str(tmp_path)) == 0
    assert lead("reject", "1001", "1", "--by", "ops") == 1                        # already decided
    g = Graph().parse(tmp_path / "incident-1001-lead-1.ttl", format="turtle")
    assert any("widget" in str(o) for o in g.objects())
    assert lead("list", "1001") == 0 and "approved by ops" in capsys.readouterr().out
