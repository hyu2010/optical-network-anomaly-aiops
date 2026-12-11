# 10. The GUI and the non-physical test case

This guide shows how to run the non-physical fault of [design doc 08](../design/08_test_case_stale_config_restore.md) and watch it in the GUI of [design doc 10](../design/10_gui.md).

## 10.1 Prepare

```bash
.venv/bin/python -m diag_agent kb build --force      # rebuild semantic memory: kb-2026.12.0, with g:intent
.venv/bin/python tools/make_fixtures.py nonphysical  # only if tests/diag_agent/fixtures/nonphysical.db is missing
```

Rebuild semantic memory whenever a file under `diag_agent/semantic_memory/`, a method script under `diag_agent/procedural_memory/grounding/methods/`, or `data/yang/intent.json` changes.

## 10.2 Run it in the terminal

```bash
.venv/bin/python -m diag_agent replay --scenario tests/diag_agent/scenarios/stale_restore_b.yaml --no-learn
```

The decision view shows three `↻ REFINE` nodes and seven checks, and ends with:

```text
committed: SW_DB_BACKUP_STALL @ B.SCC  P = 0.97689  NOTA = 0.00001
checks: CHK_OH_READ(C.OTU.line_from_B), CHK_OH_READ(B.OTU.line_to_C), CHK_CHANGE_LOG(B.OTU.line_to_C),
        CHK_SYSLOG_SEARCH(B), CHK_DB_BACKUP_STATUS(B), CHK_POPULATION(B), CHK_CONFIG_COMPARE(B)
```

Add `--tree-view trace` to see the generation lines of each refinement. The other planted causes are incidents 63 to 73 of the same fixture:

```bash
.venv/bin/python -m diag_agent replay --db tests/diag_agent/fixtures/nonphysical.db --incident 69 --no-llm --no-learn
.venv/bin/python -m diag_agent score --no-llm --db tests/diag_agent/fixtures/nonphysical.db
```

| Incident | Planted cause | Expected commit |
|---|---|---|
| 61 | Backup task stalled (KD-0417), stale restore | `SW_DB_BACKUP_STALL @ B.SCC` |
| 63 | Control-board storage fault, stale restore | `SCC_FLASH_FAULT @ B.SCC` |
| 65 | Backup disabled, stale restore | `AUTO_BACKUP_DISABLED @ B` |
| 67 | Operator rolled B's overhead back | `CFG_MANUAL_CHANGE @ B` |
| 69 | Controller rendered a template wrongly | `CTRL_MISPROVISION @ B` |
| 71 | Operator mistyped the expected trace at C | `CFG_MANUAL_CHANGE @ C` |
| 73 | As 61, with a gap in B's change log | `SW_DB_BACKUP_STALL @ B.SCC` |

Scenario options for this kind of case:

| Key | Effect |
|---|---|
| `unreachable: [B]` | No management session to those NEs. The agent answers at the grade it can reach and says "cause not determined". |
| `device_access: false` | No management plane at all. The agent behaves as before: `CONFIG_MISMATCH` at the alarmed port. |

To use an LLM for the refiner as well, add `--llm-profile env` (the scenario file sets `profile: none`).

## 10.3 Watch it in the GUI

```bash
.venv/bin/python -m diag_agent serve          # then open http://127.0.0.1:8040/ui/
```

1. In **Replay**, choose `stale restore b` and press **Run**. The incident appears in **Incident** after a few seconds.
2. Press **▶ play**, or step with the arrow keys.
3. In the **Diagnosis tree** tab, the tree grows with each step. Click a node for its detail.
4. In the **Knowledge graph** tab, the step's walk is drawn in orange over the three layers; the records it read are in the bottom band, tied to the graph by dashed bindings. Click any node to inspect it; *show its neighbours* extends the picture.
5. At a **Check** step, the inspector shows the device session: every command, its output, and for `CHK_DB_BACKUP_STATUS` the branch taken at each step.
6. The **Schema** tab shows the three schema layers; the **Notifications** tab shows the `ietf-incident` payloads, including the two with `decision: refining`.

To see the agent stop short, type `B` (or `D`) in **unreachable** and run again.

## 10.4 Plant a cause in the live simulator

```bash
curl -s -X POST http://127.0.0.1:5000/api/trigger -H 'Content-Type: application/json' -d '{
  "fault_type": "config_mismatch", "args": ["C", "C.OTU", "C.OTU.line_from_B"],
  "cause": "stale_restore", "cause_args": {"sub_cause": "kd0417"}}'
```

`cause` is one of `stale_restore` (`sub_cause`: `kd0417`, `flash_fault`, `backup_disabled`), `far_end_manual`, `far_end_controller`, `near_end_expected`. The intended configuration in `data/yang/intent.json` has dated history (a change on 2026-12-07), so a cause planted at today's wall-clock time is consistent with it only on or after that date.

## 10.5 Tests

```bash
.venv/bin/python -m pytest tests/diag_agent/test_nonphysical.py -q
```
