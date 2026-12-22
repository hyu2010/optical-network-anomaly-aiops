"""Undocumented root causes: the LLM's reading of unknown log lines stays provisional and must quote them."""

import json
from types import SimpleNamespace

from diag_agent.app import settings_from
from diag_agent.procedural_memory.decision_procedure.nodes import Nodes
from diag_agent.procedural_memory.reasoning.lines import llm_interpreter as I

LINES = [{"ne": "B", "time": "t1", "text": "XYZ: widget 7 out of range"}, {"ne": "B", "time": "t2", "text": "XYZ: done"}]


class FakeLLM:
    def __init__(self, causes):
        self.causes, self.prompt = causes, None

    def available(self, role):
        return True

    def chat(self, role, messages, **kw):
        self.prompt = messages[0]["content"]
        return {"content": json.dumps({"causes": self.causes}), "usage": {"input": 1, "output": 1}}


def test_only_a_cause_that_quotes_its_line_is_kept():
    good = {"line": 1, "quote": "widget 7 out of range", "cause": "The widget failed.", "confidence": "sure"}
    llm = FakeLLM([good, dict(good, line=2), dict(good, quote="widget 8 out of range"), dict(good, line=99), "junk"])
    r = I.run(llm, "step", [], LINES, ["B.SCC"])
    assert [c["cause"] for c in r["causes"]] == ["The widget failed."] and len(r["rejected"]) == 3
    assert r["causes"][0]["confidence"] == "low"
    assert r["causes"][0]["condition"] == "other" and r["causes"][0]["resource"] is None
    assert "widget 7" in llm.prompt and "{lines}" not in llm.prompt


def test_without_llm_or_lines_it_abstains():
    assert I.run(None, "step", [], LINES, ["B.SCC"])["status"] == "abstain"
    assert I.run(FakeLLM([]), "step", [], [], [])["status"] == "abstain"


def test_an_empty_list_without_a_reason_is_asked_again():
    llm = FakeLLM([])
    r = I.run(llm, "step", [], LINES, ["B.SCC"])
    assert r["status"] == "abstain" and r["usage"] == {"input": 2, "output": 2}


def test_unrecognised_lines_are_collected_once():
    ev = [{"ne": "B", "time": "t1", "text": "a", "type": None}, {"ne": "B", "time": "t0", "text": "b", "type": "KNOWN"}]
    obs = [{"steps": [{"fields": {"events": ev}}]}] * 2
    assert [e["text"] for e in I.unrecognised_lines(obs)] == ["a"]


def _nodes(read_only_first=True):
    checks = {"CUT": {"interrupting": True}, "READ": {"interrupting": False}}
    n = object.__new__(Nodes)
    n.d = SimpleNamespace(cfg={"advisor": {"read_only_first": read_only_first, "gate_p": 0.05}},
                          sem=SimpleNamespace(checks=lambda: checks))
    n._can_refine = lambda state, h: h["refinable"]
    return n


def test_an_interrupting_check_waits_for_causes_that_can_be_read():
    st = {"ledger": {"post": {"H1": 0.7, "H2": 0.2}}, "hypotheses": {"H1": {"refinable": False}, "H2": {"refinable": True}}}
    assert _nodes()._refine_before(st, {"check_id": "CUT"}) == "H2"
    assert _nodes()._refine_before(st, {"check_id": "READ"}) is None
    assert _nodes(False)._refine_before(st, {"check_id": "CUT"}) is None
    st["ledger"]["post"]["H2"] = 0.01
    assert _nodes()._refine_before(st, {"check_id": "CUT"}) is None


def test_the_interpreter_can_be_switched_off():
    assert settings_from(**{"agent.interpreter.enabled": False}).get("agent.interpreter.enabled") is False
