# 08 — Test Case: A Non-Physical Fault. Trail-Trace Mismatch Traced to a Stale Configuration Restore

**Status: implemented.** `tests/diag_agent/test_nonphysical.py` passes; the numbers below are the output of
`diag-agent replay --scenario tests/diag_agent/scenarios/stale_restore_b.yaml` (no LLM, warm episodic memory). The knowledge-graph design behind it is doc 09; the GUI that plays it is doc 10.

This test case shows `diag_agent` diagnosing a service outage that has no physical cause. It follows *Beyond Physical Faults* (Janz, December 2026). The symptom is a trail-trace and payload-type mismatch at `C.OTU.line_from_B`. The root cause is three grades below it, on another network element:

```
SW defect KD-0417 on B (release V100R022C00): the database backup task has been stalled since 12-04   root cause
  └─► SCC warm reset on B at 09:28:07 restores the last good backup, dated 12-03                       mechanism
        └─► overhead settings provisioned on 12-07 at B.OTU.line_to_C are lost                         manifestation
              └─► OTU_TIM, ODU_PM_TIM, OPU_PLM at C.OTU.line_from_B; ch2 and ch4 down                  symptoms
```

No alarm names B. None of the discriminating evidence is in the data lake: the agent fetches each item from the devices, decides from each answer what to fetch next, and proposes new causes as the answers come in.

**Why this fault.**

- **It fits the test bed.** The simulator already injects `config_mismatch` on an OTU receive port. Before this work the agent committed `CONFIG_MISMATCH @ C.OTU.line_from_B` in one cycle with no check. That answer names a class of manifestation at the alarmed port and says nothing about which end is wrong or why. The alarm cascade is reused unchanged; only the management-plane state behind it is new (doc 09 §8).
- **It spans all three classes** of Table 1 of the note. The manifestation is a *configuration* fault, its rivals include a *management-system* fault (controller mis-provisioning) and two physical look-alikes, and the root cause is an *element-software* fault.
- **The symptom is on one NE and the cause on another**, so the know-how has to cross devices.

## 1. What is demonstrated

| Requirement | Where in this test |
|---|---|
| (a) The symptom has several likely causes; generation produces several hypotheses | Three generation steps after the first pass, each proposing three or four hypotheses: which end is wrong (§4.3), how the configuration changed (§4.6), why the restore was stale (§4.9). Twelve hypotheses in all, and one more pruned by a quiet instrument. |
| (b) Winnowing runs a multi-step diagnosis procedure | Seven acquisitions on six NEs (§5), each chosen from the answer before it. One of them, `CHK_DB_BACKUP_STATUS`, is itself a branching three-step method (§4.10). |
| (c) Generation and winnowing are iterative, and new hypotheses are generated on the fly | Ten decision cycles. After every answer the ledger is updated and the advisor plans again. Three **refinement passes** return to generation when the leader is not yet a root cause. No root-cause hypothesis exists before the syslog answer that makes it worth proposing. |
| Know-how in the graph and in tools | Doc 09 §5–§6: the procedure below is written nowhere; it is assembled from cause links, expectations and acquisition methods. |
| Occurrences bound by the application (Option C) | Every log event, change record and reading carries its store identity and is bound to an entity and a type (§4, doc 09 §3). |
| ietf-incident reporting of a layered cause | §7: `updated` notifications as the cause deepens; the committed answer carries what to fix now and what to fix for good. |

## 2. The scenario

### 2.1 Network and services

`otu_OMS3_BC` is the OTU pipe from B to C. Its transmit port is `B.OTU.line_to_C` and its receive port is `C.OTU.line_from_B`. It carries ch2 (A→B→C) and ch4 (D→B→C).

### 2.2 Ground truth (hidden from the agent)

All times are UTC on 2026-12-10 unless a date is given. The incident's base time is 09:30:00.

| Time | Event | Where it is recorded |
|---|---|---|
| 12-03 02:00:04 | Last successful nightly database backup on B | B: backup status |
| 12-04 02:00:02 | Defect **KD-0417** strikes on B: the backup task `dbbackupd` blocks. No alarm, no log event. | B: process state |
| 12-05 02:00 | The same stall begins on D (same release). Latent. | D: backup status |
| 12-07 14:12:31 | Controller job `job-8112` applies template `STD26` to the B→C direction: transmitted SAPI `B-OTU-L2C/STD26`, payload type `0x21` at B; the matching expected values at C | B and C change logs; the intent (`g:intent`) |
| 12-08 11:03:10 | `noc-ops1` tightens a degrade threshold on `B.OTU.line_to_A`. Harmless. | B change log; the intent |
| 09:21:10–09:26:45 | `noc-ops2` holds a CLI session on B. **Red herring.** | AAA feed (data lake) |
| 09:27:30–09:27:52 | Controller job `job-8841` audits B. Read-only. **Red herring.** | Controller job feed (data lake) |
| 09:28:07 | B's SCC takes a warm reset (watchdog). The data plane keeps forwarding. | B syslog |
| 09:29:58 | B restores its configuration from the backup of 12-03 02:00:04 | B syslog |
| 09:30:00 | The line card re-applies the restored overhead: `B.OTU.line_to_C` transmits `OSN-B-0105` / `0x20` again. **Onset.** | B syslog; the alarm cascade at C |

**Label** (`mgmt_labels`, scorer only): manifestation `OH_TX_WRONG @ B.OTU.line_to_C`; mechanism `CFG_REVERT_ON_RESET @ B`; root `SW_DB_BACKUP_STALL @ B.SCC`.

### 2.3 Fixture and scenario

```bash
python tools/make_fixtures.py nonphysical      # tests/diag_agent/fixtures/nonphysical.db
```

It records seven `config_mismatch` incidents on `C.OTU.line_from_B`, identical in their alarms and different in the planted cause (§8). Incident 61 is this test case. The scenario file is `tests/diag_agent/scenarios/stale_restore_b.yaml`.

## 3. What the agent has to work with

| Source | Content | How it is reached |
|---|---|---|
| Data lake: alarms | 23 alarms at `C.OTU.line_from_B`, among them `OTU_TIM`, `ODU_PM_TIM`, `OPU_PLM` | Streamed, through the binder |
| Data lake: feeds | The `noc-ops2` session on B; controller job `job-8841` on B | Streamed, through the binder (`context`) |
| The map | Topology, the intended overhead of every port with its history, equipment types, endpoints, the release the inventory claims (A only) | Semantic memory |
| Devices and the controller | Running overhead, change logs, syslogs, backup status, flash health, processes; the controller's action log | Only through an acquisition method |

## 4. The reasoning, step by step

The agent clock is in seconds after 09:30:00Z. Hypothesis ids are those of the run.

### 4.1 Frame (+32.5 s)

| Ref | Item | Layer | Alarms |
|---|---|---|---|
| S3 | TraceMismatch @ C.OTU.line_from_B | OTU | `OTU_TIM`, `ODU_PM_TIM`, `OPU_PLM` (6 alarms) |
| S2 | ServerSignalFail @ C.OTU.line_from_B | OMS | `OMS_FDI`, `AU_LOP`, `HP_LOM` (keyword-correlated) |
| S4 | RegeneratorSectionErrors @ C.OTU.line_from_B | SDH | `B1_EXC` (keyword-correlated) |
| S1 | Other conditions at the same port | client | 12 alarms |
| V1, V2 | ch2 and ch4: down | service | via S3 |

**Occurrences in the change window** (15 minutes before onset), bound from the data lake: `aaa-61-…` SESSION on B at −530 s, and `job-61-…` JOB on B at −150 s.

### 4.2 First pass: generate, winnow

| Line | Result |
|---|---|
| Walk | `CONFIG_MISMATCH@C.OTU.line_from_B` .712, `SDH_B1_ERRORS@otu_OMS3_BC` .237, residual .050 |
| Correlation | `CONFIG_MISMATCH@C.OTU.line_from_B` .900 |
| Analogy | `CONFIG_MISMATCH@C.OTU.line_from_B` .807 (a verified episode at `F.OTU.line_from_E`, similarity .714) |

Prior: H1 `CONFIG_MISMATCH` .8065, H2 `SDH_B1_ERRORS` .0792. After `T_doc` and `T_gc` (H2 fails R3): **H1 .96788**, NOTA .03038.

The commit rule holds. Before this work the agent stopped here.

### 4.3 Refinement 1: which end is wrong?

`CONFIG_MISMATCH` is a manifestation, and its cause links are declared complete: the four refinements partition it, so they share all of its mass and H1 leaves the hypothesis set.

| | Hypothesis | Cause walk | Change correlation | Share of H1 |
|---|---|---|---|---|
| **H3** | `OH_TX_WRONG @ B.OTU.line_to_C`: B transmits the wrong overhead | .360 | .850 | **.6864** |
| **H4** | `OH_EXPECT_MISSET @ C.OTU.line_from_B`: C expects the wrong overhead | .324 | | .1859 |
| **H5** | `MISCONNECTION @ B.OTU.line_to_C`: another trail's signal is fed to B's port | .126 | | .0740 |
| **H6** | `OTU_RX_OH_FAULT @ C.OTU.line_from_B`: hardware fault in C's overhead processing | .090 | | .0537 |

- The **cause walk** follows `kb:CL01`–`CL04` from `kb:CONFIG_MISMATCH`, and locates each candidate with the link's role: `SELF` keeps the alarmed port, `PEER_TX_PORT` walks the OTU link to `B.OTU.line_to_C`.
- **Change correlation** finds the session and the job on B. Both types can cause modes that lie *behind* `OH_TX_WRONG` at B, so they raise H3. They are the red herrings; here they happen to point at the right element.
- Intent against state and release to defect abstain: no device has been read yet.

After winnowing (the alarms cannot tell the four apart): H3 .66434, H4 .17991, H5 .07165, H6 .05197. Nothing holds .80.

### 4.4 Check 1: the overhead at C (+92.5 s)

| Check | Answer classes (mass) | Bits | Bits/h |
|---|---|---|---|
| **`CHK_OH_READ(C.OTU.line_from_B)`** | `tx-wrong` .672 · `expect-wrong` .188 · `other-trail` .080 · `unstable` .060 | 1.3084 | **78.5** |
| `CHK_OH_READ(B.OTU.line_to_C)` | `tx-differs` · `tx-as-intended` | | 52.3 |
| `CHK_PPE_PROFILE(och_ch1)` | every hypothesis predicts a clean profile | | 5.2 |

One read at the alarmed port separates all four hypotheses; a read at B separates one from three. The acquisition walk finds `M-OH-CLI` for an OSN 9800, reachable through `mgmt-C`.

```
<C> display version
OptiX OSN 9800 system software, release V100R022C00SPC200
<C> display otu-overhead C.OTU.line_from_B
  Port                 : C.OTU.line_from_B        TIM detection : enabled   TIM action : enabled
  Expected SAPI        : B-OTU-L2C/STD26          Expected PT   : 0x21
  Received SAPI        : OSN-B-0105               Received PT   : 0x20
<C> (wait 10 s)
<C> display otu-overhead C.OTU.line_from_B          (identical)
```

| Compared | Result |
|---|---|
| Expected at C against the intent of `C.OTU.line_from_B` | Equal |
| Received against the intent of `B.OTU.line_to_C` | Differ |
| Read 1 against read 2 | Stable |
| Received SAPI against the intended SAPI of every other port | No match |
| Received against the *earlier* intent of `B.OTU.line_to_C` | **Equals the value intended until 2026-12-07T14:12:31Z** |

Answer **`tx-wrong`**, pattern `earlier-intent`. `T_check`: H3 0; H4, H5, H6 −8. **H3 .99263.**

### 4.5 Check 2: the overhead at B, by the confirm rule (+152.5 s)

H3's own Required prediction, that B transmits something other than the intent, can be tested by a one-minute read and has not been. C's view of B is inference; B's own reading is evidence.

```
<B> display version
OptiX OSN 9800 system software, release V100R022C00
<B> display otu-overhead B.OTU.line_to_C
  Transmitted SAPI     : OSN-B-0105               Transmitted PT : 0x20
```

Answer **`tx-differs`**. **H3 .99692.** Opening the session also read B's release from the device: the map has no claim for B.

### 4.6 Refinement 2: how did B's overhead change?

`OH_TX_WRONG` is a manifestation with documented causes. An `updated` notification reports it (§7): correcting B's port would end the outage. The diagnosis continues, because that would not say whether it will happen again.

| | Hypothesis | Cause walk | Change corr. | Intent vs state | Release → defect | Share of H3 |
|---|---|---|---|---|---|---|
| **H7** | `CFG_REVERT_ON_RESET @ B` | .280 | | .562 | .400 | **.3109** |
| **H8** | `CTRL_MISPROVISION @ B` | .280 | .513 | .094 | | .2229 |
| **H9** | `CFG_MANUAL_CHANGE @ B` | .340 | .337 | .094 | | .1940 |
| **H3°** | `OH_TX_WRONG`, cause not documented | | | | | .2722 |
| *pruned* | `BOARD_REPLACED_UNPROVISIONED @ B.OTU` | quiet instrument: no EquipmentDown at B.OTU | | | | |

- **Change correlation** puts the controller job (2.5 minutes before onset) and the session (9 minutes) behind H8 and H9. The red herrings now hold 42% of the mass between them.
- **Intent against state** reads the pattern of §4.4: the value is an earlier intended one. A restore leaves that pattern; a typo or a wrong template usually does not.
- **Release to defect:** B reads `V100R022C00`, and KD-0417 of that release shows as a mode that lies behind `CFG_REVERT_ON_RESET`. That is exposure, not occurrence, so the line keeps a residual of .60.
- These cause links are not complete, so the pooled residual stays on **H3°**. It predicts nothing at this grade.

### 4.7 Check 3: who changed the port? (+212.5 s)

| Check | Answer classes (mass) | Bits | Bits/h |
|---|---|---|---|
| **`CHK_CHANGE_LOG(B.OTU.line_to_C)`** | `none` .584 · `controller` .222 · `user` .194 | 1.3932 | **83.6** |
| `CHK_SYSLOG_SEARCH(B)` | | | 53.6 |
| `CHK_CTRL_ACTION_LOG(B)` | | | 45.8 |

```
<B> display config-change-log resource B.OTU.line_to_C from 2026-12-10T09:14:59Z to 2026-12-10T09:30:10Z
  No records in the interval.
  Log sequence on this element: 20381..20388 (contiguous)
<B> display config-change-log resource B.OTU.line_to_C last 1
  Seq 20387  2026-12-07 14:12:31  origin netconf:ctrl-01 job-8112  resource B.OTU.line_to_C  set tx-pt=0x21 tx-sapi=B-OTU-L2C/STD26
```

Answer **`none`**. The log is contiguous, so it is complete over the window and the absence counts: `T_occ` gives H8 and H9 −8. The last record on the port set the *intended* values: the device once held the intent and has changed since with no record. It is bound as occurrence `chg:B:20387`.

**H7 .53054, H3° .46465.** Both red herrings fall together. H7 leads only because its rivals fell; nothing it predicts has been seen. The agent may not commit, and the controller's action log is never read: H8 is already out.

### 4.8 Check 4: did B restart? (+272.5 s)

```
<B> display logbuffer from 2026-12-10T09:14:59Z to 2026-12-10T09:30:10Z | include SCC/|CFG/|OTU/5/OH_APPLY
  Dec 10 09:28:07 B SCC/4/RESET: warm reset, reason=watchdog(software exception in cfgd)
  Dec 10 09:29:58 B CFG/5/RESTORE: configuration restored from backup db dated 2026-12-03T02:00:04Z, 176 items
  Dec 10 09:30:00 B OTU/5/OH_APPLY: B.OTU.line_to_C tx overhead applied
```

The three lines are recognised by the patterns of `kb:LE_SCC_RESET`, `kb:LE_CFG_RESTORE` and `kb:LE_OH_APPLY`, and bound as `log:B:2026-12-10T09:28:07Z:SCC_RESET` and so on. The classifier adds one comparison with the map: the backup date is older than the last change of the port.

Answer **`reset+restore`** (0.9972 bits, 59.8 bits/h). A hypothesis that does not predict a restart gives it the chance of a coincidence: 2 per year over a 15-minute window is −9.8 nats, clipped to −8. **H7 .99968.**

### 4.9 Refinement 3: why was the newest backup a week old?

`CFG_REVERT_ON_RESET` is a mechanism. A second `updated` notification reports it.

| | Hypothesis | Cause walk | Release → defect | Share of H7 |
|---|---|---|---|---|
| **H10** | `SW_DB_BACKUP_STALL @ B.SCC` (KD-0417) | .324 | .700 | **.5102** |
| **H11** | `AUTO_BACKUP_DISABLED @ B` | .288 | | .1459 |
| **H12** | `SCC_FLASH_FAULT @ B.SCC` | .288 | | .1459 |
| **H7°** | `CFG_REVERT_ON_RESET`, cause not documented | | | .1980 |

Release to defect now names a candidate directly. Change correlation and intent against state abstain. The three candidates are an element-software fault, a configuration fault and a physical fault.

### 4.10 Check 5: the backup health of B, a branching method (+392.5 s)

`M-DBBK-CLI` is the one method whose steps branch. Its steps are entities of the graph (`kb:M_DBBK_CLI_s1` … `s3`), generated from the script, and the tree records each one.

| Step | Command on B | Read | Branch taken |
|---|---|---|---|
| s1 | `display database backup-status` | auto backup enabled; last success 12-03 02:00:04 (175.6 h ago) | otherwise → s2. *Against H11.* |
| s2 | `display flash health` | 0 bad blocks, 0 write errors | otherwise → s3. *Against H12.* |
| s3 | `display process dbbackupd`; `display logbuffer from … \| include DBMS/3` | blocked since 12-04 02:00:02; no `DB_BACKUP_FAIL` event | `s3.state eq blocked` → **`stalled-silent`** |

1.1626 bits, 34.9 bits/h. H11 and H12 get −8. **H10 .72001, H7° .27941.**

The signature is KD-0417's, yet H10 stays below .80: one element cannot tell a defect of the release from something peculiar to B, and "cause not documented" predicts nothing and so loses nothing. (Had the answer been `storage-fault` or `disabled`, it would have been a *conclusive* observation of the cause itself, and H7° would have fallen with it: §8.)

### 4.11 Check 6: the population, and the commit (+572.5 s)

`M-POP` opens a session to every element and reads its release, backup status and backup process.

| NE | Release (read) | Last successful backup | `dbbackupd` | Signature |
|---|---|---|---|---|
| A | V100R022C00 | 12-10 | running | no |
| **B** | V100R022C00 | 12-03 | blocked | **yes** |
| **D** | V100R022C00 | 12-04 | blocked | **yes** |
| C, E, F | V100R022C00SPC200 | 12-10 | running | no |

Answer **`same-release-only`** (0.8554 bits, 17.1 bits/h). `T_pop` (tau 0.7): H10 0, every other −4.

| | H10 | H7° | H3° | NOTA |
|---|---|---|---|---|
| **Posterior** | **.97689** | .02305 | .00003 | < .00001 |

**COMMIT `SW_DB_BACKUP_STALL @ B.SCC`** at 09:39:32.5Z, nine and a half minutes after the first alarm, after six remote reads and no field check.

### 4.12 Verification (+692.5 s) and closure

The mechanism predicts that *every* item committed on B after the backup date has reverted, and nothing else. `CHK_CONFIG_COMPARE(B)` reads the running configuration and compares it with the intent:

| Resource | Item | Running | Intent | Intent since |
|---|---|---|---|---|
| B.OTU.line_to_C | tx-sapi | OSN-B-0105 | B-OTU-L2C/STD26 | 12-07 14:12:31 |
| B.OTU.line_to_C | tx-pt | 0x20 | 0x21 | 12-07 14:12:31 |
| B.OTU.line_to_A | deg-threshold | 1e-5 | 1e-6 | 12-08 11:03:10 |

Answer `after-backup-only`: the prediction holds. The third item is a second, silent casualty of the same restore, which no alarm would have found.

**Resolve advice** attached to the incident:

> Now: Re-apply the intended trail trace and payload type on B.OTU.line_to_C. Cause: Restart the backup task on B, force a database backup and upgrade to the fixed release. Exposure: A, D run the same release and should be checked and upgraded. Items to re-apply on B: B.OTU.line_to_A deg-threshold = 1e-6 (running 1e-5); B.OTU.line_to_C tx-pt = 0x21 (running 0x20); B.OTU.line_to_C tx-sapi = B-OTU-L2C/STD26 (running OSN-B-0105).

The scripted repair at 09:55:10Z clears the incident. The incident graph `g:incident/<no>` is written with the three causes of the chain and the identities of every record cited (doc 09 §3).

## 5. The procedure the agent assembled

Read as a procedure, the path taken is a multi-step diagnosis. No step was scripted in advance.

| # | Go to | Do | Read | If | Then |
|---|---|---|---|---|---|
| 1 | C | `display otu-overhead C.OTU.line_from_B`, twice | Expected and received SAPI, PT | Expected = intent; received ≠ intent, stable, no other trail's value | The far end transmits it wrong |
| 2 | B | `display otu-overhead B.OTU.line_to_C` | Transmitted SAPI, PT | Transmitted ≠ intent | Manifestation located. **Generate causes.** |
| 3 | B | `display config-change-log` on the port over the change window | Records, origin, sequence range | No record, log contiguous | Neither a user nor the controller changed it |
| 4 | B | `display logbuffer` over the window, filtered | Reset time and reason; backup date of the restore | Reset and restore found; backup older than the port's last change | Mechanism found. **Generate causes.** |
| 5 | B | Backup status → flash health → process state and `DBMS/3` log search | Auto backup, last success, bad blocks, task state, failure events | Enabled, stale, storage healthy, task blocked, no failure event | The signature of KD-0417 |
| 6 | A–F | `display version`, backup status, process state | Release, last success, task state | Same signature on the release, none outside it | **Commit** the root cause |
| 7 | B | `display current-configuration`, compared with the intent | Drifted items and when each was intended | All intended after the backup date | Verified; the list is the repair |

## 6. The diagnosis tree (decision view)

```
Incident — what is the root cause of Trace mismatch on C.OTU.line_from_B?
├── Q R3: At least 70% of relevant symptoms are explained? ─ violated ─▶ H2 out
└── ↻ REFINE 1/4: CONFIG_MISMATCH @ C.OTU.line_from_B  P = 0.96788 is a manifestation, not a root cause
    └── Q [check] CHK_OH_READ(C.OTU.line_from_B) via M-OH-CLI: 1.3084 bits, 1 min, 78.5 bits/h
        ├── [a] tx-wrong (0.672: H3)  ✔
        │   └── Q [check] CHK_OH_READ(B.OTU.line_to_C) via M-OH-CLI (confirm)
        │       └── [a] tx-differs  ✔
        │           └── ↻ REFINE 2/4: OH_TX_WRONG @ B.OTU.line_to_C  P = 0.99692 is a manifestation
        │               └── Q [check] CHK_CHANGE_LOG(B.OTU.line_to_C) via M-CHGLOG-CLI: 1.3932 bits, 83.6 bits/h
        │                   ├── [a] none (0.584)  ✔
        │                   │   └── Q [check] CHK_SYSLOG_SEARCH(B) via M-SYSLOG-CLI: 0.9972 bits, 59.8 bits/h
        │                   │       ├── [a] reset+restore (0.531)  ✔
        │                   │       │   └── ↻ REFINE 3/4: CFG_REVERT_ON_RESET @ B  P = 0.99968 is a mechanism
        │                   │       │       └── Q [check] CHK_DB_BACKUP_STATUS(B) via M-DBBK-CLI: 1.1626 bits, 34.9 bits/h
        │                   │       │           ├── [a] stalled-silent (0.708)  ✔
        │                   │       │           │   └── Q [check] CHK_POPULATION(B) via M-POP: 0.8554 bits, 17.1 bits/h
        │                   │       │           │       ├── [a] same-release-only (0.720)  ✔
        │                   │       │           │       │   └── ◆ COMMIT SW_DB_BACKUP_STALL @ B.SCC   P = 0.97689
        │                   │       │           │       │       ├── ✓ verify CHK_CONFIG_COMPARE(B): 3 items, all after the backup date
        │                   │       │           │       │       └── ✓ cleared: repair
        │                   │       │           │       └┄ [b] this-element-only (0.280) ┄▶ COMMIT CFG_REVERT_ON_RESET @ B
        │                   │       │           ├┄ [b] disabled (0.146)       ┄▶ COMMIT AUTO_BACKUP_DISABLED @ B
        │                   │       │           └┄ [c] storage-fault (0.146)  ┄▶ COMMIT SCC_FLASH_FAULT @ B.SCC
        │                   │       └┄ [b] none (0.469) ┄▶ COMMIT OH_TX_WRONG @ B.OTU.line_to_C
        │                   ├┄ [b] controller (0.222) ┄▶ COMMIT CTRL_MISPROVISION @ B
        │                   └┄ [c] user (0.194)       ┄▶ COMMIT CFG_MANUAL_CHANGE @ B
        ├┄ [b] expect-wrong (0.188) ┄▶ COMMIT OH_EXPECT_MISSET @ C.OTU.line_from_B
        ├┄ [c] other-trail (0.080)  ┄▶ COMMIT MISCONNECTION @ B.OTU.line_to_C
        └┄ [d] unstable (0.060)     ┄▶ COMMIT OTU_RX_OH_FAULT @ C.OTU.line_from_B
```

The dashed branches are forward plans: what the agent would do for each other answer. A forward "COMMIT" of a mode that is not a root cause would in fact be followed by a further refinement.

**Node model.** No new node kind. A refinement is a `decision` node with `detail.decision = "refine"`, under which its `generate`, `pruned` and `hypothesis` nodes hang. A `check` node of an acquisition carries `detail.method`, `detail.walk` (the acquisition walk), `detail.expects` and, once run, `detail.acq` (the session transcript, the parsed fields, the occurrences bound). `diag-agent tree <no> --view trace` shows all of it; the GUI (doc 10) plays it.

## 7. The ietf-incident payload sequence

| Time | Notification | `decision` | Probable causes | Category |
|---|---|---|---|---|
| 09:30:32.5Z | `raised` | in-progress | — | network |
| 09:32:32.5Z | `updated` | **refining** | overhead-transmit-mismatch @ B | network |
| 09:34:32.5Z | `updated` | **refining** | + software-defect @ B (the mechanism) | device-software |
| 09:39:32.5Z | `updated`, task `diagnosed` | **committed** | + software-defect @ B.SCC (the root cause) | device-software |
| 09:41:32.5Z | `updated`, task `finished` | committed | resolve advice extended with the repair scope | |
| 09:45:00Z | `updated` | committed | acknowledged | |
| 09:55:10Z | `cleared` | | | |

The first refinement (which end) is not reported: `CONFIG_MISMATCH` at C was never a cause worth acting on. The first `refining` notification arrives two minutes after the incident was raised and already says which port on which NE to correct.

The mechanism and the root cause share `node-ref` B and the cause name `software-defect`, and the list key is `node-ref cause-name`, so they are one entry with two resources and both grades in its `detail`:

```json
"probable-cause": [
  { "node-ref": "B", "network-ref": "optical-topo",
    "cause-name": "diag-agent-incident-ext:overhead-transmit-mismatch",
    "detail": "Manifestation. Wrong overhead transmitted by the far-end port (OH_TX_WRONG at B.OTU.line_to_C); P = 0.99692.",
    "resource": [{ "name": "B.OTU.line_to_C", "cause-name": "diag-agent-incident-ext:overhead-transmit-mismatch",
                   "detail": "CHK_OH_READ: expected B-OTU-L2C/STD26 / 0x21 (= intent); received OSN-B-0105 / 0x20 (≠ intent of B.OTU.line_to_C); stable; …" }] },
  { "node-ref": "B", "network-ref": "optical-topo",
    "cause-name": "diag-agent-incident-ext:software-defect",
    "detail": "Mechanism. Configuration reverted by a restore after a control-plane restart (CFG_REVERT_ON_RESET at B); P = 0.99968. Root. Software defect: the configuration-database backup task stalls silently; SW_DB_BACKUP_STALL at B.SCC; P = 0.97689; runner-up CFG_REVERT_ON_RESET at B, P = 0.02305. Known defect KD-0417: …; fixed in V100R022C00SPC200.",
    "resource": [{ "name": "B", "…": "…" }, { "name": "B.SCC", "…": "…" }] }
]
```

Device reads and the records they found are incident `events`, cited as `probable-events` by their store identity: `read:otu-overhead:C.OTU.line_from_B@2026-12-10T09:31:32Z`, `chg:B:20387`, `log:B:2026-12-10T09:28:07Z:SCC_RESET`. Their types are `diag-agent-incident-ext:config-read` and `log-event` (base `inc:notif`); in strict mode both are `ietf-incident:notif`.

Additions to `diag-agent-incident-ext` (doc 06): the cause names `overhead-transmit-mismatch`, `overhead-expected-mismatch`, `misconnection`, `manual-configuration-change`, `controller-misprovisioning`, `board-unprovisioned`, `backup-disabled`, `software-defect`, `storage-fault`, `overhead-processing-fault`; the event types `config-read` and `log-event`; and the decision value `refining`. The incident model has no cause name for software, so `software-defect` derives from `service-misconfiguration` and the category `device-software` carries the class.

## 8. Variants

Same alarms, different planted cause. `python -m diag_agent score --no-llm --db tests/diag_agent/fixtures/nonphysical.db`:

| Incident | Planted cause | Path | Committed | Checks |
|---|---|---|---|---|
| 61 | `stale_restore` / `kd0417` | This document | `SW_DB_BACKUP_STALL @ B.SCC` P .977 | 7 |
| 63 | `stale_restore` / `flash_fault` | As 61 to step 5; s2 finds 37 bad blocks: `storage-fault`, a conclusive observation | `SCC_FLASH_FAULT @ B.SCC` P .998 | 6 |
| 65 | `stale_restore` / `backup_disabled` | As 61 to step 5; s1 finds the backup disabled | `AUTO_BACKUP_DISABLED @ B` P .998 | 6 |
| 67 | `far_end_manual` | The change log answers `user` (`cli:noc-ops2`). The session of §2.2 is now the cause. | `CFG_MANUAL_CHANGE @ B` P .998 | 3 |
| 69 | `far_end_controller` | The change log answers `controller`; the controller's action log shows `job-8841` rendering a `STD26` request as the old values | `CTRL_MISPROVISION @ B` P 1.000 | 4 |
| 71 | `near_end_expected` | Check 1 answers `expect-wrong`; refinement at C; the change log of C answers `user` | `CFG_MANUAL_CHANGE @ C` P 1.000 | 3 |
| 73 | `kd0417` with a gap in B's change log | The empty change-log answer is **declined** (the source is not complete); the syslog decides | `SW_DB_BACKUP_STALL @ B.SCC` P .977 | 7 |

All seven commit the planted root cause and the whole chain. Three further cases are run by the tests through scenario options:

| Case | Result |
|---|---|
| B unreachable (`unreachable: [B]`) | Check 1 still runs at C. The causes behind `OH_TX_WRONG` cannot be told apart, so the agent **collapses** them and commits `OH_TX_WRONG @ B.OTU.line_to_C` "(cause not determined)". Scored partial. |
| D unreachable | The population check finds the signature on B only and is declined. The agent commits the mechanism, `CFG_REVERT_ON_RESET @ B` (cause not determined). |
| No management plane (`device_access: false`, or fixture `variants.db` #15) | Unchanged behaviour: `CONFIG_MISMATCH @ C.OTU.line_from_B`, no check. |

With an LLM (`--llm-profile env`), the refiner line joins the pool. In an early run with prompt v1 it weighed the controller .55 and the operator .35 in refinement 2, following the red herrings; the change log refuted both and the run committed the same chain at P .982.

**Refiner prompt v3 (22 December 2026).** Prompt v1 listed the session and the audit job as "evidence" next to the device readings. v3 keeps findings, context and checks not run yet apart, and asks what kind of event occurred, not only when. Mean weights in refinement 2, `DeepSeek-V4.1-Flash-1214`, 8000-token limit, 20 replies per prompt for the first group and 10 for the others:

| Incidents | Candidate | v1 | v3 |
|---|---|---|---|
| 61, 63, 65, 67, 73 (identical prompt) | `CTRL_MISPROVISION` (the job is a read-only audit) | .44 | .12 |
| | `CFG_MANUAL_CHANGE` | .43 | .59 |
| | `CFG_REVERT_ON_RESET` | .11 | .19 |
| 69 | `CTRL_MISPROVISION` (true) | .73 | .64 |
| 71 | `CFG_MANUAL_CHANGE` (true) | .74 | .69 |

v3 discounts the audit and still ranks the true cause first in every reply for 69 and 71. In the first group the operator session now leads in 19 of 20 replies, which is right only for 67. This is a better-informed LLM line, not a better diagnosis: the committed cause was already correct with v1 and without an LLM. With v3, one full live run of incident 61 committed the same chain; checks, effort and probability were not compared. The rule was written after seeing these scenarios and has not been tried on others.

## 9. Acceptance criteria

`tests/diag_agent/test_nonphysical.py`. The scorer, alone, reads the labels.

| # | Assertion |
|---|---|
| B1 | COMMIT `SW_DB_BACKUP_STALL @ B.SCC`; the chain is `CONFIG_MISMATCH` → `OH_TX_WRONG @ B.OTU.line_to_C` → `CFG_REVERT_ON_RESET @ B`; all three grades match the label. |
| B2 | Three refinement decisions, each with at least three candidates; after the first, no hypothesis holds .80. |
| B3 | At least six acquisitions before the commit, on B and C at least; sessions to all six NEs; every command starts with `display`; none refused. The backup check records steps s1, s2, s3 with their branches and graph step nodes. |
| B4 | Every check is followed by a synthesis; the root-cause hypothesis is created no earlier than the syslog answer. |
| B5 | The two red herrings hold at least .40 of the split in refinement 2 and less than .01 each at the end; the controller's action log is never read. |
| B6 | After the change log and after the backup check the leader is below .80; after the population check it is above. |
| B7 | With a gap in the change log, the absence term is declined and the root cause is still found. |
| B8 | No field check, at most 8 checks, 3 refinements, commit within 12 minutes. |
| B9 | `raised` first, `cleared` last; a notification with only the manifestation; one with the manifestation and the software defect; decisions pass through `refining` to `committed`; `probable-events` ⊆ `events`; the advice has its Now, Cause and Exposure parts. All payloads validate. |
| B10 | The substrate reads no management table; the label reader is not used; every device access is by `device_access` and not after the agent clock. |
| B11 | No credentials reference and no raw command in any payload, hypothesis or ledger. |
| B12 | Two runs give byte-identical tree JSON and ledger history. |
| — | Variants 61–73 commit the planted cause; the unreachable and no-management-plane cases behave as in §8; the acquisition walk and the method steps are reachable by SPARQL; no occurrence is in the graph. |

The fibre-cut tests and the twelve physical variants are unchanged (9/12 commits, 0 wrong).

## 10. Limits of this test case

- **The shares and residuals are hand-set.** With them, the far end leads from refinement 1 (.686) because change correlation finds activity on B. Without the two red herrings the near and far ends start nearly level.
- **Refinement 1 is silent.** It is not reported to the client, because `CONFIG_MISMATCH` at C is a class and not an actionable cause.
- **`T_pop` at −4 carries the commit.** It is a judgement: weaker than a direct read, stronger than a missing Expected item. With D unreachable the agent correctly stops at the mechanism.
- **Refinement 2 cannot be decided by the LLM.** Incidents 61, 63, 65, 67 and 73 give the refiner the same prompt although the operator is the cause in 67 and the restore in the others. The planted operator and controller faults also put back the earlier intended value, so that value does not point to a restore here. Only the change log separates them; how often the LLM ranks the true mechanism first is therefore a weak measure.
- **The knowledge graph is sufficient by construction.** Every cause, prediction and method is documented, so these scenarios cannot show whether an LLM adds value.
- **The mock devices are static after onset.** The repair is scripted; the agent does not re-read the overhead after it.
