"""Live LLM smoke test. Runs only with DIAG_LIVE_LLM=1 and a configured key; never prints the key."""

from __future__ import annotations

import os

import pytest

pytestmark = pytest.mark.live


@pytest.fixture(scope="module")
def live_settings(settings):
    if os.environ.get("DIAG_LIVE_LLM") != "1":
        pytest.skip("set DIAG_LIVE_LLM=1 to call the real endpoint")
    prof = settings.profile_for("proposer")
    if not (prof.base_url and prof.model and prof.api_key):
        pytest.skip("no LLM endpoint configured in .env")
    return settings


def test_live_endpoint_answers_json(live_settings):
    from diag_agent.app import build_llm
    llm = build_llm(live_settings)
    llm.cache = None
    r = llm.chat("orchestrator", [{"role": "user", "content": 'Reply with the JSON object {"ok": true}.'}], json_mode=True)
    assert '"ok"' in r["content"]
    key = live_settings.profile_for("proposer").api_key
    assert key not in repr(r)


def test_live_fibre_cut(live_settings, tmp_path):
    from .conftest import run_scenario
    agent, st = run_scenario(live_settings, tmp_path, no_llm=False, cache_mode="off")
    agent.close()
    c = st["decision_info"]["committed"]
    assert (c["mode"], c["location"]) == ("FIBRE_CUT", "span_OMS3_BC")
    assert st["budget"]["llm_calls"] >= 1


def test_live_stale_restore(live_settings, tmp_path):
    """Non-physical case (doc 08) with the LLM proposer and refiner: the ledger, not the LLM, decides."""
    from diag_agent.app import Agent, RunOptions, load_scenario
    from .test_nonphysical import SCENARIO
    sc = load_scenario(SCENARIO)
    sc["llm"] = {}                                    # the scenario file pins profile none; use the configured one
    opts = RunOptions(db=sc["incident_db"], incident=sc["raw_incident_id"], scenario=sc, cache_mode="off",
                      incidents_store=str(tmp_path / "incidents.sqlite"), validate="always", learn=False)
    agent = Agent(live_settings, opts)
    st = agent.run()
    agent.close()
    c = st["decision_info"]["committed"]
    assert (c["mode"], c["location"]) == ("SW_DB_BACKUP_STALL", "B.SCC")
    assert [x["mode"] for x in st["chain"]] == ["CONFIG_MISMATCH", "OH_TX_WRONG", "CFG_REVERT_ON_RESET"]
    refiner = [n for n in st["tree"] if n["kind"] == "generate" and n["detail"].get("line") == "llm"
               and str(n["detail"].get("pass", "")).startswith("refine")]
    assert len(refiner) == 3 and any(n["detail"]["status"] == "ok" for n in refiner)
    # guardrail: the refiner may weigh only candidates the cause walk reached
    for n in refiner:
        walk = next(g for g in st["tree"] if g["kind"] == "generate" and g["detail"].get("line") == "cause_walk"
                    and g["detail"].get("pass") == n["detail"]["pass"])
        assert set(n["detail"]["dist"]) <= set(walk["detail"]["dist"])
    key = live_settings.profile_for("proposer").api_key
    assert key not in repr(st["tree"]) and "vault:" not in repr(st["tree"])
