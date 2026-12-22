# 11 — Confirming a Provisional Cause

**Status: implemented 2026-12-22, with one check and approval on the command line.** Results: §7.

## 1. Problem

When the graph holds no cause behind the committed answer, the LLM reads the unrecognised log lines and proposes leads (doc 09 §9). Without this step a lead is only text. In the upgrade test case the LLM found the right line in all 30 samples that had one, but also gave a lead in 15 of 30 samples that had none, and its confidence did not separate the two.

**Goal:** test a lead with a read-only check, and report the result without overstating it.

**Not a goal:** committing an undocumented root cause automatically.

## 2. Flow

```
commit (root cause not documented)
  └─ LLM reads the unrecognised lines ──▶ lead
       └─ match the lead to a check ──▶ none fits: "unconfirmed, no check available"
            └─ run the check ──▶ weigh the answer ──▶ supported | refuted | inconclusive
                                                          └─ a person approves or rejects
```

1. **Lead.** Besides its quote, it carries two fields: `condition`, chosen from a closed list (§3), and `resource`. A lead without a valid value for both stays unconfirmed.
2. **Match.** Code, not the LLM, looks up the check for that condition. The LLM never writes a command.
3. **Check.** It goes through the normal dispatcher and allowlist. Only remote, read-only, non-interrupting checks are allowed. At most 2 per incident, within the existing check budget.
4. **Weigh.** §4.
5. **Report.** The committed answer and its probability do not change. The lead is shown under it with its status.

## 3. What a lead can be checked against

`CHK_ALARM_AUDIT` does not fit: it only looks for alarms that a documented hypothesis predicts. One check was added:

| Item | Definition |
|---|---|
| Check | `CHK_BOARD_ALARM_HISTORY(board)`, remote, read-only, about 1 minute |
| Question | Which hardware alarms were raised or active on this board in the window before the failure? |
| `condition` it serves | `hardware-alarm` |
| Supports the lead | A record names the same alarm as the quoted line, and was raised in the window, before the failed step |
| Refutes the lead | No such record, **and** the history covers the whole window. Other alarms do not matter |
| Inconclusive | Anything else: history incomplete, the quoted line names no alarm, or the alarm was raised long before or after the failed step |

"The same alarm" means that an identifier in the quoted line (capitals joined by underscores) appears in the record. The failed step is the time at which the check behind the committed answer saw it.

It reads history, not only the current state, because the alarm may have cleared since. It is generic: it holds no knowledge about upgrades, so the test keeps its missing cause.

The closed list starts with `hardware-alarm` and `other`. `other` has no check. More conditions are added only together with a check.

## 4. The ledger

The lead gets **its own small ledger**, conditional on the committed step. It has two entries: the lead, and "cause not documented". It is kept separate because in the main ledger an uncertain lead would pull the committed answer below the 0.80 threshold.

| Input | Value | Why |
|---|---|---|
| Starting share of the lead | 0.20 | Low on purpose; the same for every lead |
| Check supports it | -2 nats on "cause not documented" | Weak: the check and the log line may report the same event |
| Check refutes it | -4 nats on the lead | |
| Inconclusive | 0 | |
| LLM confidence, and the quoted line | **Not used** | Confidence did not separate leads; the line is why the lead exists |

Resulting share of the lead: **supported 0.65, inconclusive 0.20, refuted 0.005**.

These values are set by hand, not measured. The report therefore shows the status word, not the number; the number stays in the trace.

**A lead is never committed, whatever its share.** This is a rule in the code, not a result of the threshold: a second supporting check would give 0.93. The check shows that the condition existed, not that it caused the failure.

## 5. Approval

A supported lead waits for a person, who sees the quoted line, the check's answer, and what is inference.

```
python -m diag_agent lead list    <incident>
python -m diag_agent lead approve <incident> <n> --by <name> --reason "..."
python -m diag_agent lead reject  <incident> <n> --by <name> --reason "..."
```

- **Approve:** only a supported lead. The verdict is stored beside the incident, and a draft knowledge entry is written to `data/diag_agent/review/`. The agent never loads that folder and never edits the graph.
- **Reject:** any lead.
- A verdict is final, and it is not published as a notification.

The diagnosis does not wait for this; the incident is reported first.

## 6. Where it is

| Part | Content |
|---|---|
| `interpreter.v3.md`, `llm_interpreter.py` | `condition` and `resource`, with validation. A malformed reply is asked for once more |
| `kb-nonphysical.ttl`, `m_almhist_cli.yaml` | The check, its observable and its method. `termKind "lead"`: no term in the main ledger |
| `nodes.py`, `graph.py` | The `confirm_lead` node between the commitment and the report |
| `reasoning/leads.py` | Matching, the small ledger, the draft entry |
| `incident_server/store.py`, `cli.py` | The verdicts and the `lead` command |
| `ne_shell.py` | `display alarm history board <board>`, **a mock**. A real element needs its own method |
| Configuration | `interpreter.confirm: true` |

The step sends the LLM no more log text than before.

## 7. Test

The upgrade variants at K1, 10 samples each (`deepseek-v4-flash`, prompt `interpreter.v3.md`):

| Variant | Expected | Result |
|---|---|---|
| U1, U2 (hardware alarm) | Supported, awaiting approval | 20 of 20 supported |
| U3 (process not good) | Unconfirmed: no check fits, and the register's meaning is not in the graph | 10 of 10 unconfirmed |
| U6, U7 (no real clue) | Never supported | 0 of 20 supported; 6 of 20 false leads, all unconfirmed |
| **U8, new:** the same alarm has been active for months | Inconclusive | 10 of 10 |
| **U9, new:** the log names an alarm that a complete history does not contain | Refuted | 10 of 10 |

**Criteria, all met:** no lead is supported in U3, U6, U7, U8 or U9; U1 and U2 are supported in at least 8 of 10 samples; no committed answer changes; all existing tests pass.

In full diagnoses the lead was supported in 9 of 10 runs of U1 and 9 of 9 of U2. The one miss was a malformed reply; since then the agent asks once more.

## 8. Limits

- **It covers one kind of lead.** Most false leads seen so far ("waiting for the boot loader update") have no check. They stay unconfirmed; they are not refuted.
- **The test is favourable.** We wrote both the check and the simulated alarm history. U8 and U9 are there to make it less so; real logs would be better.
- **"Refuted" can be wrong** if the element names the alarm differently in its log and in its history. In U9 the two sources simply contradict each other.
- **"Supported" can still be wrong**, when the alarm is real but unrelated and happens to fall in the window. That is why a person approves.

## 9. Decisions taken (2026-12-22)

One check to start with. Approval on the command line first, the GUI later. The alarm history is mocked in the simulator.
