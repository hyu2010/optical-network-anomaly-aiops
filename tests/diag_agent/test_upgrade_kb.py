"""The software-upgrade knowledge (kb-upgrade.ttl) and the generic log classifier.

The knowledge is incomplete on purpose: see the header of kb-upgrade.ttl."""

import pytest

from diag_agent.app import build_semantic, settings_from
from diag_agent.procedural_memory.grounding.classify import log_class
from diag_agent.procedural_memory.grounding.parsers import PARSERS


@pytest.fixture(scope="module")
def sem(tmp_path_factory):
    """Always built from the TTL files, never from a store cached before they changed."""
    return build_semantic(settings_from(**{"memory.semantic.path": str(tmp_path_factory.mktemp("kb") / "semantic.trig")}))


def test_upgrade_alarm_leads_to_the_rollback_and_its_documented_causes(sem):
    at = sem.alarm_type("SWDL_UPGRADE_FAIL")
    assert at["condition"] == "SoftwareUpgradeFailed" and at["possible_causes"] == ["UPGRADE_ROLLED_BACK"]
    assert len(sem.cause_links("UPGRADE_ROLLED_BACK")) == 7
    assert {l["cause"] for l in sem.cause_links("UPG_NESOFT_EXIT")} == {"UPG_MODULE_INIT_FAIL", "UPG_PLL_INIT_FAIL"}


def test_host_service_failure_has_no_documented_cause(sem):
    assert sem.mode("UPG_HOST_SERVICE_FAIL")["grade"] == "Mechanism"
    assert not sem.cause_links("UPG_HOST_SERVICE_FAIL")


def test_this_unit_of_a_board_is_the_board_itself(sem):
    """Boards are typed with their subclass (SCCBoard, OTUBoard, ...), so the walk must not ask for the exact type Board."""
    boards = sem.resources_of_kind("board")
    assert {"B.SCC", "B.OTU", "B.WSS"} <= set(boards)
    assert all(sem.resolve_location("this_unit", b) == [b] for b in boards)
    assert sem.resolve_location("this_unit", "C.OTU.line_from_B") == ["C.OTU"]
    assert sem.resolve_location("this_unit", "B") == []


def _classify(sem, lines, answers):
    text = "\n".join(f"  Dec 15 09:29:{i:02d} B {l}" for i, l in enumerate(lines))
    fields = PARSERS["syslog"](text, {"sem": sem, "t_iso": "2026-12-15T09:35:00Z"})
    return log_class(sem, "B", {"l1": fields}, {"answers": answers, "t_from": "", "t_to": ""})


def test_log_class_follows_the_order_of_the_script_and_never_quotes_a_raw_line(sem):
    answers = [["UPG_DOWNLOAD_FAIL", "download-fail"], ["UPG_SERVICE_UP_HOST", "service-up-host"]]
    a = _classify(sem, ["SWDLLOG: x Recv Pdt Service Up Result: 0x1", "PPSWDL: secret words"], answers)
    assert a["class"] == "service-up-host" and a["attrs"]["unrecognised"] == 1
    assert "secret" not in str(a) and "Recv Pdt" not in str(a)
    b = _classify(sem, ["SWDLLOG: x Recv Pdt Service Up Result: 0x1", "SWDLLOG: Download file fail!"], answers)
    assert b["class"] == "download-fail"


def test_log_class_does_not_take_an_unknown_line_for_a_known_one(sem):
    a = _classify(sem, ["SWDLLOG: Recv Pdt Service Up Result: 0x17"], [["UPG_SERVICE_UP_HOST", "service-up-host"]])
    assert a["class"] == "none" and "1 log line(s) not recognised" in a["detail"]
