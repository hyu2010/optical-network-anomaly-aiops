# 07 — Test Case: Diagnosing a Fibre Cut on span_OMS3_BC

This test case shows, end to end and step by step, how `diag_agent` diagnoses a simulator fibre cut. It covers:

- the case frame;
- hypothesis generation, including the KG-walk-guardrailed LLM;
- winnowing;
- the Bayesian ledger;
- check selection;
- the commit;
- how the diagnosis tree grows;
- the `ietf-incident` JSON payloads.

**Why this fault.** `span_OMS3_BC` (B→C) carries two channels, ch2 (A→B→C) and ch4 (D→B→C). A cut looks at first like several other faults: a cut of the whole cable section, an amplifier failure at B, or a board failure at B. The alarms, and above all the receivers that stay *quiet*, separate most of them. The agent still tests its answer with one remote check, the PPE profile, before it commits.

**Where the numbers come from.** Every number in §2 to §7 is from a real run of the committed scenario on 22 December 2026, with warm episodic memory and the recorded LLM replies (`deepseek-v4-flash`). The run is deterministic: repeating it gives the same tree. An earlier version of this document used a hand calculation on an imagined incident; its numbers differ. To reproduce the run:

```bash
python -m diag_agent replay --scenario tests/diag_agent/scenarios/fiber_cut_oms3.yaml \
    --cache-mode read_only --tree-view trace
```

## 1. What is demonstrated

| Requirement | Where in this test |
|---|---|
| Agent-led KG walk guardrailing the LLM | §4.2, the LLM's tool trace and the validation of its proposals |
| Winnowing | §4.4, likelihood terms; a prediction stays pending until its observation window closes |
| Analogy with episodic memory | §4.2, the analogy line |
| Bayesian synthesis | §4.4 and §4.6, the ledger tables |
| Diagnosis tree, displayable | §5, the decision view and the Mermaid tree |
| ietf-incident JSON payloads | §6 and `examples/*.json` |

## 2. Set-up

1. **Installation and semantic memory.** See the [installation guide](../user-guide/01-installation.md). `python -m diag_agent kb build` loads the ontology, the KB (`kb-2026.12.0`) and the lab-mesh topology into `data/diag_agent/semantic.trig`.
2. **Frozen incident.** The simulator draws random polling delays, so the test replays a frozen database, `tests/diag_agent/fixtures/fiber_cut_oms3.db`. Raw incident **42** is the unsuppressed alarm view and 43 the suppressed one. Both start at `2026-11-02T09:30:00Z`.
3. **Episodic memory (warm mode).** `tests/diag_agent/fixtures/episodes_warm.sqlite` holds 11 closed episodes from earlier replays. Two of them are fibre cuts, on `span_OMS1_AC` and `span_OMS6_DE`. None involves OMS3.
4. **LLM.** The replies are replayed from a cassette, so no network access is needed.
5. **Scenario script.** `tests/diag_agent/scenarios/fiber_cut_oms3.yaml`:

   ```yaml
   incident_db: tests/diag_agent/fixtures/fiber_cut_oms3.db
   raw_incident_id: 42
   view: raw
   ppe_access: on_demand
   llm:
     profile: env
     cache:
       mode: read_only
       path: tests/diag_agent/cassettes/fiber_cut_oms3.sqlite
       recorded: { model: deepseek-v4-flash, proposer_max_tokens: 2000 }   # part of the cassette key; used in read_only mode only
   episodic: tests/diag_agent/fixtures/episodes_warm.sqlite
   client_script:                      # the OSS side, driven by the replay clock
     - { at: "+40s",       rpc: incident-diagnose,    input: { ticket-no: TT-20261102-0042 } }
     - { at: "09:35:00Z",  rpc: incident-acknowledge, input: { ticket-no: TT-20261102-0042 } }
     - { at: "10:40:00Z",  rpc: incident-resolve,     input: { ticket-no: TT-20261102-0042 } }
   repair: { at: "10:52:10Z", clears: root_symptoms, note: "break found 7.0 km from B, spliced" }
   field_oracle: enabled               # not used in this run (no field check is chosen)
   ```
6. **Run.** Use the command above. Add `--step` for the interactive step-through (doc 05 §4). Without it, the replay runs to closure and prints the final tree.

## 3. What the substrate holds, and what the agent sees

The agent sees an alarm only when its *observed* time (`created_at + t_observed_ms`) is at or before the agent clock. `t_offset_ms`, `fault_type` and `fault_target`, and the PPE emitter rows, are invisible to it (doc 01 §5.3).

The incident has 67 alarms. All but one are reported at C; the exception is a backward defect at B. The ones that matter most:

| Observed (s after 09:30:00Z) | Row | Alarm or observation | Resource | Container |
|---|---|---|---|---|
| +0.37 | 1 | `OMS_SSF` (first alarm) | C.FIU.line_from_B | span_OMS3_BC |
| +0.91 | 5 | `IN_PWR_LOW` | C.FIU.line_from_B | span_OMS3_BC |
| +1.15 | 8 | `R_LOS` (OCh) | C.OTU.line_from_B | otu_OMS3_BC |
| +1.97 | 14 | `OTU_SSF` | C.OTU.line_from_B | otu_OMS3_BC |
| +2.65 | 17 | `OTS_LOS` | C.FIU.line_from_B | span_OMS3_BC |
| +3.08 | 20 | `ODU_PM_SSF` | C.OTU.client_ch2 | odu_ch2 |
| +3.43 | 21 | `MUT_LOS` | C.FIU.line_from_B | span_OMS3_BC |
| +7.26 | 32 | `OTU_BDI` | B.OTU.line_to_C | otu_OMS3_BC |
| +12.17 | PPE row | Detector: `step` on och_ch2, z = 107.0 km, −30 dB, confidence 0.95 | drop at C | — |
| +15.83 | PPE row | Detector: `step` on och_ch4, z = 87.0 km, −30 dB, confidence 0.95 | drop at C | — |
| +36.51 | 57 | `ODU_PM_SSF` | C.OTU.client_ch4 | odu_ch4 |

The PPE rows are reachable only through `CHK_PPE_PROFILE`, because the PPE access mode is `on_demand`.

**Lengths.** `span_OMS3_BC` is 60 km. Channel ch2 runs over 160 km, of which the first 100 km are `span_OMS2_AB`, so z = 107.0 km is 7.0 km into `span_OMS3_BC`. Channel ch4 runs over 140 km and enters `span_OMS3_BC` at 80 km, so z = 87.0 km is the same point.

## 4. The reasoning, step by step

### 4.1 Cycle 0: framing (agent clock +32.4 s)

The first alarm arrives at +0.372 s. Framing waits for the hold (32 s) and runs at +32.372 s. By then 53 of the 67 alarms have arrived.

**Onset interval.** Each alarm bounds the onset between one poll cadence before it was observed and the moment it was observed. The intersection over all alarms, with 0.2 s of slack, is **[−0.381 s, +0.372 s]**.

**Case frame.** The 53 alarms fold into eight items:

| Ref | Item | Layer | Alarms | First seen (s) |
|---|---|---|---|---|
| S1 | LossOfSignal @ C.FIU.line_from_B | OTS | 20 (`OTS_LOS`, `MUT_LOS`, `CHAN_LOS`, …) | 0.37 |
| S2 | LowInputPower @ C.FIU.line_from_B | OTS | 1 (`IN_PWR_LOW`) | 0.91 |
| S3 | LossOfSignal @ C.OTU.line_from_B | OCh | 17 (`R_LOS` and its suppression children, including `OTU_SSF`) | 1.06 |
| S4 | InputPowerAbnormal @ C.FIU.line_from_B | OTS | 2 (`IN_PWR_ABN`, `RX_POWER_ABNORMAL`) | 1.54 |
| S5 | ServerSignalFail @ C.OTU.client_ch2 | ODU | 1 (`ODU_PM_SSF`) | 3.08 |
| S6 | OtherCondition @ C.FIU.line_from_B: alarms with no documented condition, not counted as symptoms | — | 10 | 4.19 |
| S7 | PreFecDegraded @ C.FIU.line_from_B | OTU | 1 (`BEFFEC_EXC`) | 4.41 |
| S8 | BackwardDefect @ B.OTU.line_to_C | OTU | 1 (`OTU_BDI`) | 7.26 |

| Ref | Service or shared element |
|---|---|
| V1 | ch2: down, via S5 |
| V2 | ch4: at risk, because its path includes `otu_OMS3_BC` |
| E1 to E8 | `span_OMS3_BC`, `OMS3`, `otu_OMS3_BC`, and the boards `B.FIU`, `B.OA`, `B.OTU`, `C.FIU`, `C.OTU`: on the path of both services |

**Quiet instruments.** 36 instruments in scope reported nothing. The ones that decide this case:

| Instrument | Layer | Window closes (s) | A signal loss there would point to |
|---|---|---|---|
| A.FIU.line_from_B, D.FIU.line_from_B | OTS | 7.4 | a fault of a whole board, amplifier or element at B |
| B.FIU.line_from_C | OTS | 7.4 | a cut of both fibres, or a dead board at C |
| A.OTU.line_from_B, D.OTU.line_from_B, B.OTU.line_from_C | OCh | 12.4 | the same, one layer up |
| C.OTU.client_ch4 | ODU | 62.4 (still open) | — |
| A, B, C, D | Equipment | 122.4 (still open) | an equipment fault |

**Role form**, used for analogy: `{LOS[OTS]@rx_of_span, LOS[OCH]@rx_of_otu, LowPwr[OTS]@rx_of_span, PwrAbn[OTS]@rx_of_span, PreFEC[OTU]@rx_of_span, SSF[ODU]@client_drop, BDI[OTU]@tx_of_otu; services: 1 down, 1 at risk}`.

**Incident raised.** `incident-no` 1001 is assigned, with name "Loss of signal on span_OMS3_BC". The `raised` notification is sent.

### 4.2 Cycle 1, propose: four generation lines

**Abduction walk.** From the symptoms, the inverse location roles lead back to the resources where a documented fault could cause them. The walk finds 14 candidates and scores each by the symptoms it explains, less the required effects that are missing at quiet instruments. No relevant symptom is left unexplained, so the residual is 0.05.

| Candidate | Score | Weight |
|---|---|---|
| FIBRE_CUT@span_OMS3_BC | 8 | .40 |
| SECTION_CUT@OMS3 | 4: explains the same, but two required effects are missing | .20 |
| SPAN_LOSS_INCREASE@span_OMS3_BC | 4 | .20 |
| RX_POWER_DRIFT@C.FIU.line_from_B | 3 | .15 |
| *pruned* AMP_FAIL@B.OA | 0: A.FIU.line_from_B is quiet | — |
| *pruned* BOARD_POWER_LOSS@B.FIU | −3: A.FIU.line_from_B is quiet | — |
| *pruned* BOARD_POWER_LOSS@B.OTU | −3: A.OTU.line_from_B is quiet | — |
| *pruned* NE_POWER_LOSS@B | −3: A.FIU.line_from_B is quiet | — |

Four more candidates, at A or on `span_OMS2_AB`, are pruned because B.FIU.line_from_A, or B.OTU.line_from_A, is quiet.

**Alarm correlation.** The documented causes of S1's alarms are FIBRE_CUT, SECTION_CUT, AMP_FAIL, BOARD_POWER_LOSS and NE_POWER_LOSS. The quiet instruments rule out all but the fibre cut, which gets 0.90, with residual 0.10.

**Analogy.** Of the 11 episodes, the two fibre cuts are the most similar (0.824), so the residual is 0.05 + 0.5 × (1 − 0.824) = 0.138. Each past conclusion is carried over to this incident by its relation to the symptoms, so both become `FIBRE_CUT@span_OMS3_BC`. Less similar episodes add the other candidates in the pooling table.

**LLM proposer (`deepseek-v4-flash`, cassette).** Four calls. The tool trace was:

```
1 frame_get()
2 kg_term("upstream_span", "S1")       → [span_OMS3_BC]
3 kg_term("supporting_span", "S1")     → []
4 kg_term("shared", "E1")              → [span_OMS3_BC]
5 kg_term("upstream_tx_unit", "S1")    → [B.FIU]
6 kg_modes("span_OMS3_BC")             → [CONNECTOR_DIRTY, FIBRE_CUT, SPAN_LOSS_INCREASE]
7 kg_modes("B.OA")                     → [AMP_FAIL, BOARD_POWER_LOSS]
8 kg_modes("B.FIU")                    → [BOARD_POWER_LOSS]
```

| Proposal | Location term | Weight |
|---|---|---|
| FIBRE_CUT | `upstream_span(S1)` | .44 |
| CONNECTOR_DIRTY | `upstream_span(S1)` | .14 |
| SPAN_LOSS_INCREASE | `upstream_span(S1)` | .12 |
| AMP_FAIL | `upstream_amplifier(S1)` = B.OA | .12 |
| BOARD_POWER_LOSS | `upstream_tx_unit(S1)` = B.FIU | .06 |
| BOARD_POWER_LOSS | `this_unit(S1)` = C.FIU | .04 |
| none of these | | .08 |

All six pass validation (doc 04 §5.3): each fault mode is documented for its location, and each location was reached by the walk. Three of them, CONNECTOR_DIRTY, AMP_FAIL and BOARD_POWER_LOSS at C.FIU, come from the LLM alone. None is the cause.

### 4.3 Pooling (four lines, weight 1 each)

| | Hypothesis |
|---|---|
| H1 | FIBRE_CUT@span_OMS3_BC |
| H2 | SPAN_LOSS_INCREASE@span_OMS3_BC |
| H3 | RX_POWER_DRIFT@C.FIU.line_from_B |
| H4 | SECTION_CUT@OMS3 |
| H5 | CONNECTOR_DIRTY@span_OMS3_BC |
| H6 | BOARD_POWER_LOSS@B.FIU |
| H7 | AMP_FAIL@B.OA |
| H8 | NE_POWER_LOSS@B |
| H9 | BOARD_POWER_LOSS@C.FIU |

| | H1 | H2 | H3 | H4 | H5 | H6 | H7 | H8 | H9 | NOTA |
|---|---|---|---|---|---|---|---|---|---|---|
| Walk | 0.400 | 0.200 | 0.150 | 0.200 |  |  |  |  |  | 0.050 |
| Correlation | 0.900 |  |  |  |  |  |  |  |  | 0.100 |
| Analogy | 0.419 | 0.183 | 0.101 |  |  | 0.067 |  | 0.092 |  | 0.138 |
| LLM | 0.440 | 0.120 |  |  | 0.140 | 0.060 | 0.120 |  | 0.040 | 0.080 |
| **Prior** | **0.5398** | **0.1258** | **0.0626** | **0.0500** | **0.0350** | **0.0317** | **0.0300** | **0.0230** | **0.0100** | **0.0921** |

### 4.4 Cycle 1, winnowing at +32.4 s

| Hypothesis | Required effects missing (window closed, instrument alive) | Still pending or not observable |
|---|---|---|
| H1 FIBRE_CUT@span_OMS3_BC | none; 6 predictions matched | ch4 signal fail and service down (until 62.4 s); PPE not read |
| H2 SPAN_LOSS_INCREASE@span_OMS3_BC | none, but loss of signal is unexplained | PPE not read |
| H3 RX_POWER_DRIFT@C.FIU.line_from_B | none, but loss of signal is unexplained | PPE not read |
| H4 SECTION_CUT@OMS3 | LOS at B.FIU.line_from_C and B.OTU.line_from_C | signal fail at B.OTU.line_from_C (until 32.384 s) |
| H5 CONNECTOR_DIRTY@span_OMS3_BC | none, but no alarm is explained | PPE not read |
| H6 BOARD_POWER_LOSS@B.FIU | LOS at A.FIU.line_from_B and D.FIU.line_from_B | equipment down (until 122.4 s) |
| H7 AMP_FAIL@B.OA | LOS at A and D, at both the FIU and the OTU | equipment down (until 122.4 s); PPE not read |
| H8 NE_POWER_LOSS@B | the same four | equipment down (until 122.4 s) |
| H9 BOARD_POWER_LOSS@C.FIU | LOS from C at A, B, D and F | equipment down (until 122.4 s) |

For the board failures (H6 and H9), the KB documents LOS at the peer receivers and no further cascade, as the simulator behaves (doc 03 §8). H6 therefore also leaves most symptoms unexplained: the loss at the OTU, the client signal fail and the service outage.

`T_doc` charges 2 nats for each missing required effect, 0.6 for each missing expected effect, and 2 for each unexplained symptom, down to −8. `T_gc` charges 4 nats for each violated consistency rule, for at most two. The rules violated are R1 by H4 and H7; R2 and R3 by H2, H3 and H5; R1, R2 and R3 by H6; R1, R3 and R6 by H8; and R1, R2, R3 and R6 by H9.

| | H1 | H2 | H3 | H4 | H5 | H6 | H7 | H8 | H9 | NOTA |
|---|---|---|---|---|---|---|---|---|---|---|
| `T_doc` (tau 0.7) | 0 | -8 | -8 | -4 | -8 | -8 | -8 | -8 | -8 | -2 |
| `T_gc` (tau 0.3) | 0 | -8 | -8 | -4 | -8 | -8 | -4 | -8 | -8 | -2.8915 |
| **Posterior** | **0.98077** | 7.7e-05 | 3.8e-05 | 0.00166 | 2.1e-05 | 1.9e-05 | 6.1e-05 | 1.4e-05 | 6.0e-06 | **0.01733** |

For example, H1 keeps its prior, .5398, and NOTA becomes .0921 × exp(0.7 × −2 + 0.3 × −2.8915) = .00954. After normalising over all hypotheses, P(H1) = .98077. The entropy falls from 2.31 to 0.15 bits.

### 4.5 Cycle 1, decide and plan

**Commit test.**

| Condition | Result |
|---|---|
| P(H1) ≥ 0.80 | ✓ (.98077) |
| NOTA < 0.20 | ✓ (.01733) |
| No required prediction of the leader is pending | ✓ |
| Required predictions that a cheap remote check can test have been tested | **✗**: `CHK_PPE_PROFILE(och_ch2)` has not been run |
| Largest single debit against the leader ≤ 4.5 nats | ✓ (0) |

The decision is **CONTINUE**. The probability is already high enough. What holds the commit back is the **confirmation rule**: a fibre cut must show a step in the power profile, and reading the profile takes one minute, so the agent must look before it commits.

**Advisor.**

| Check | Bits/h |
|---|---|
| CHK_WAIT (to +62.4 s) | 10.6 |
| **CHK_PPE_PROFILE(och_ch2)** | **4.9** (0.0813 bits, 1 min) |
| CHK_PPE_PROFILE(och_ch4) | 4.9 |
| CHK_ALARM_AUDIT(C) | 2.7 |

The confirmation rule overrides this ranking and selects `CHK_PPE_PROFILE(och_ch2)`, so the LLM orchestrator is not called. The check has little left to tell (0.08 bits), because the agent already expects a hard step in `span_OMS3_BC` with probability .987.

### 4.6 Cycle 2: the check answer and its evaluation (+92.4 s)

The answer arrives after the check's one minute:

```
och_ch2: step-hard, z = 107.0 km → span_OMS3_BC, 7.0 km from B (of 60), −30 dB
```

Meanwhile the client signal fail on ch4 has arrived (+36.5 s). It matches H1's pending prediction and becomes item S9. H1 now has 9 predictions matched and none missing. H4 loses more ground: B.OTU.line_from_C stayed quiet for signal fail as well, and so did the backward defect at C, so its `T_doc` goes from −4 to −6.6.

| | H1 | H2 | H3 | H4 | H5 | H6 | H7 | H8 | H9 | NOTA |
|---|---|---|---|---|---|---|---|---|---|---|
| `T_doc` (tau 0.7) | 0 | -8 | -8 | -6.6 | -8 | -8 | -8 | -8 | -8 | -2 |
| `T_gc` (tau 0.3) | 0 | -8 | -8 | -4 | -8 | -8 | -4 | -8 | -8 | -2.8915 |
| `T_ppe` (tau 0.7) | 0 | -8 | -8 | 0 | -8 | 0 | -8 | 0 | 0 | -2 |
| `T_gc_ppe` (tau 0.3) | 0 | -4 | -4 | -4 | -4 | -4 | -4 | -4 | -4 | -1.622 |
| **Posterior** | **0.99723** | 8.7e-08 | 4.3e-08 | 8.3e-05 | 2.4e-08 | 5.9e-06 | 6.9e-08 | 4.3e-06 | 1.9e-06 | **0.00267** |

All terms are recomputed from the evidence held so far, so nothing is counted twice. `T_ppe` applies to the hypotheses that predict another profile. `T_gc_ppe` is rule R7: a located step must lie where the hypothesis puts one.

**Commit test.** All five conditions hold: P = .99723, NOTA = .00267, nothing required is pending, the profile has been read, and the largest debit is 0.

The decision is **COMMIT FIBRE_CUT@span_OMS3_BC**, 7.0 ± 0.4 km from B. The scorer, which alone may read the labels, gives a position error of 0.002 km.

### 4.7 Verification

After a commit the agent waits for any prediction of the committed cause that is still pending. Here there is none, so it goes straight to closure. The equipment windows (+122.4 s) belong to other hypotheses and are not waited for.

### 4.8 Closure

| Time | Event |
|---|---|
| 09:30:40Z | The OSS's `incident-diagnose` with a ticket **joins** task `dx-1001-1` |
| 09:35:00Z | `incident-acknowledge` → `updated` notification |
| 10:40:00Z | `incident-resolve` is accepted, because a cause is committed |
| 10:52:10Z | The scripted repair clears the root symptoms → `cleared` (+4930 s) |

**Learning.** With learning on, the episode is written with verification `repair_confirmed`, and the RFC 9940 incident graph `g:incident/1001` is published. The repair note puts the break at 7.0 km from B, as diagnosed.

## 5. How the diagnosis tree grows

**Decision view at the end of the run:**

```
Incident 1001 — what is the root cause of Loss of signal on span_OMS3_BC?
├── Q R3: At least 70% of relevant symptoms are explained? ─ violated ─▶ H2, H3, H5, H6, H8, H9 out (IG 0.83 bit)
├── Q R2: Every observed service-down is predicted by the hypothesis? ─ violated ─▶ H2, H3, H5, H6, H9 out (IG 0.80 bit)
├── Q LossOfSignal at A.FIU.line_from_B (window closed +7.4 s)? ─ no ─▶ H6, H7, H8 out (IG 0.47 bit)
├── Q LossOfSignal at D.FIU.line_from_B (window closed +7.4 s)? ─ no ─▶ H6, H7, H8 out (IG 0.47 bit)
├── Q LossOfSignal at B.FIU.line_from_C (window closed +7.4 s)? ─ no ─▶ H4, H9 out (IG 0.40 bit)
├── Q LossOfSignal at A.OTU.line_from_B (window closed +12.4 s)? ─ no ─▶ H7, H8 out (IG 0.37 bit)
└── Q [check] CHK_PPE_PROFILE(och_ch2): 0.0813 bits, 1 min, 4.9 bits/h   ✔ done +92.4 s
    └── [a] step-hard@span_OMS3_BC -30.0 dB step 7.0 km into span_OMS3_BC (z = 107.0 km) (0.9872: H1)  ✔
        ├── Q R7: A located PPE step/slope lies where the hypothesis says? ─ violated ─▶ H2, H3, H4, H5, H6, H7, H8, H9 out (IG 0.89 bit)
        ├── Q PPE profile of och_ch2 as predicted? ─ step-hard@span_OMS3_BC ─▶ H2, H3, H5, H7 out (IG 0.79 bit)
        ├── Q LossOfSignal at D.OTU.line_from_B (window closed +12.4 s)? ─ no ─▶ H7, H8 out (IG 0.37 bit)
        ├── Q ServerSignalFail at A.OTU.line_from_B (window closed +32.4 s)? ─ no ─▶ H7, H8 out (IG 0.37 bit)
        ├── Q ServerSignalFail at D.OTU.line_from_B (window closed +32.4 s)? ─ no ─▶ H7, H8 out (IG 0.37 bit)
        ├── Q LossOfSignal at B.OTU.line_from_C (window closed +12.4 s)? ─ no ─▶ H4 out (IG 0.36 bit)
        └── ◆ COMMIT FIBRE_CUT @ span_OMS3_BC, 7.0 ± 0.4 km   P = 0.99723  NOTA = 0.00267
            └── ✓ cleared +4930 s: repair — break found 7.0 km from B, spliced (FIBRE_CUT @ span_OMS3_BC)
```

The questions under the root were answered in cycle 1 from evidence already held. Those under answer [a] were answered in cycle 2. The check shows one branch, because the advisor plans ahead only for answers that are likely enough, and every other answer had a probability below .01.

The **trace view** (`--tree-view trace`) also shows:

- the frame;
- the four `generate` nodes with their distributions;
- 12 `pruned` nodes: 8 from the walk and 4 from the correlation;
- the `analogy` node with the most similar episode;
- the nine `hypothesis` nodes with their priors;
- two `evaluate` and `synthesis` pairs, one per cycle.

**Final tree in Mermaid** (`--format mermaid`):

```mermaid
flowchart TD
  n01["Incident 1001 — what is the root cause of Loss of signal on span_OMS3_BC?"]
  n30{"Q R3: At least 70% of relevant symptoms are explained? ─ violated ─▶ H2, H3, H5, H6, H8, H9 out (IG 0.83 bit)"}
  n31{"Q R2: Every observed service-down is predicted by the hypothesis? ─ violated ─▶ H2, H3, H5, H6, H9 out (IG 0.80 bit)"}
  n32{"Q LossOfSignal at A.FIU.line_from_B (window closed +7.4 s)? ─ no ─▶ H6, H7, H8 out (IG 0.47 bit)"}
  n33{"Q LossOfSignal at D.FIU.line_from_B (window closed +7.4 s)? ─ no ─▶ H6, H7, H8 out (IG 0.47 bit)"}
  n34{"Q LossOfSignal at B.FIU.line_from_C (window closed +7.4 s)? ─ no ─▶ H4, H9 out (IG 0.40 bit)"}
  n35{"Q LossOfSignal at A.OTU.line_from_B (window closed +12.4 s)? ─ no ─▶ H7, H8 out (IG 0.37 bit)"}
  n37[/"Q [check] CHK_PPE_PROFILE(och_ch2): 0.0813 bits, 1 min, 4.9 bits/h   ✔ done +92.4 s"/]
  n38("[a] step-hard@span_OMS3_BC -30.0 dB step 7.0 km into span_OMS3_BC (z = 107.0 km) (0.9872: H1)  ✔")
  n40{"Q R7: A located PPE step/slope lies where the hypothesis says? ─ violated ─▶ H2, H3, H4, H5, H6, H7, H8, H9 out (IG 0.89"}
  n41{"Q PPE profile of och_ch2 as predicted? ─ step-hard@span_OMS3_BC ─▶ H2, H3, H5, H7 out (IG 0.79 bit)"}
  n42{"Q LossOfSignal at D.OTU.line_from_B (window closed +12.4 s)? ─ no ─▶ H7, H8 out (IG 0.37 bit)"}
  n43{"Q ServerSignalFail at A.OTU.line_from_B (window closed +32.4 s)? ─ no ─▶ H7, H8 out (IG 0.37 bit)"}
  n44{"Q ServerSignalFail at D.OTU.line_from_B (window closed +32.4 s)? ─ no ─▶ H7, H8 out (IG 0.37 bit)"}
  n45{"Q LossOfSignal at B.OTU.line_from_C (window closed +12.4 s)? ─ no ─▶ H4 out (IG 0.36 bit)"}
  n47(["◆ COMMIT FIBRE_CUT @ span_OMS3_BC, 7.0 ± 0.4 km   P = 0.99723  NOTA = 0.00267"])
  n48(["✓ cleared +4930 s: repair — break found 7.0 km from B, spliced (FIBRE_CUT @ span_OMS3_BC)"])
  n01 --> n30
  n01 --> n31
  n01 --> n32
  n01 --> n33
  n01 --> n34
  n01 --> n35
  n01 --> n37
  n37 --> n38
  n38 --> n40
  n38 --> n41
  n38 --> n42
  n38 --> n43
  n38 --> n44
  n38 --> n45
  n38 --> n47
  n47 --> n48
```

## 6. The ietf-incident payload sequence

| # | Time | Payload |
|---|---|---|
| 1 | 09:30:32.372Z | Notification `raised`: ch2 and ch4, critical, 53 events, `decision: in-progress` |
| 2 | 09:30:40Z | RPC `incident-diagnose` (ticket) → output `task-id dx-1001-1`; notification `updated` with the ticket number |
| 3 | 09:31:32.372Z | Notification `updated`: probable cause `fibre-cut`, 68 events (67 alarms and the PPE event), P .997235 |
| 4 | 09:31:32.372Z | Two task notifications: `diagnosed`, then `finished` |
| 5 | 09:35:00Z | RPC `incident-acknowledge` → notification `updated`, acknowledged |
| 6 | 10:40:00Z | RPC `incident-resolve` |
| 7 | 10:52:10Z | Notification `cleared` |

The probable cause, as carried in notification 3 (extended mode):

```json
{
  "probable-causes": {
    "probable-cause": [
      {
        "node-ref": "B",
        "network-ref": "optical-topo",
        "cause-name": "diag-agent-incident-ext:fibre-cut",
        "detail": "FIBRE_CUT at span_OMS3_BC; P = 0.99723; runner-up SECTION_CUT at OMS3, P = 0.00008.",
        "resource": [
          {
            "name": "span_OMS3_BC",
            "cause-name": "diag-agent-incident-ext:fibre-cut",
            "detail": "Break 7.0 +/- 0.4 km from B on a 60 km span; PPE step -30.0 on och_ch2 at z = 107.0 km."
          }
        ]
      }
    ]
  }
}
```

The files in `examples/` show the format of each payload, including the request, response and error messages. They were written by hand for the earlier version of this example, so their numbers and port names differ from this run. `python docs/design/examples/validate.py` checks them against the YANG modules.

## 7. Step-through transcript (abridged)

```
$ python -m diag_agent replay --scenario tests/diag_agent/scenarios/fiber_cut_oms3.yaml --cache-mode read_only --step
[frame]       onset [-0.4, +0.4] s · 8 items · 2 services · 8 shared · 36 quiet
[pool]        H1 .5398 · H2 .1258 · H3 .0626 · H4 .0500 · H5 .0350 · H6 .0317 · H7 .0300 · H8 .0230 · H9 .0100 · NOTA .0921
[evaluate]    cycle 1 at +32.4 s: H1 6✓ 0✗ 2⧗ · H4 6✓ 2✗ 4⧗ · H7 6✓ 4✗ 7⧗ · …
[synthesize]  H1 .98077 · H4 .00166 · NOTA .01733                      entropy 2.31 → 0.15 bits
[decide]      continue (confirmation rule: PPE profile not read)
[plan]        CHK_PPE_PROFILE(och_ch2), 1 min
[check]       +92.4 s: step-hard, −30 dB, 7.0 km into span_OMS3_BC
[evaluate]    cycle 2 at +92.4 s: H1 9✓ 0✗ 0⧗ · H4 8✓ 4✗ 0⧗ · …
[synthesize]  H1 .99723 · H4 .00008 · NOTA .00267                      entropy 2.31 → 0.03 bits
[decide]      COMMIT FIBRE_CUT @ span_OMS3_BC, 7.0 ± 0.4 km
[closure]     cleared +4930 s: repair, break found 7.0 km from B
```

## 8. Acceptance criteria and scoring harness

`tests/diag_agent/test_fiber_cut.py` asserts the following against the replay. The scorer, alone, reads the fixture's labels.

| # | Assertion |
|---|---|
| A1 | The decision is COMMIT on `FIBRE_CUT` at `span_OMS3_BC`. The fitted position is within 2 km of the emitter's planted position (scorer-only `ppe_anomalies` row with `is_root = 1`). |
| A2 | At commit, P ≥ 0.80 and NOTA < 0.20. The agent commits in ≤ 2 decision cycles, using 1 remote check and no field check. |
| A3 | No required effect counts against the leader. The ODU SSF on ch4 is pending in cycle 1 and matched in cycle 2. |
| A4 | The LLM line succeeds, and none of its accepted proposals failed validation (cassette run only). |
| A5 | The tree has every node kind: `root`, `frame`, `generate` (exactly 4), `hypothesis`, `pruned` (≥ 4), `evaluate`, `question` (≥ 3), `check`, `answer`, `synthesis`, `decision` and `verify`. |
| A6 | Every notification validates against the YANG modules. `probable-events` ⊆ `events`; `incident-no` is constant; and the key `[name type incident-qualifier]` is unchanged across all notifications. |
| A7 | **Leakage.** The substrate access log shows no read of `fault_type`, `fault_target`, `t_offset_ms`, `group_id` or `is_root = 1` rows by any component except the scorer. |
| A8 | **Determinism.** Two runs with the cassette produce byte-identical tree JSON and ledger history. |
| A9 | `--no-llm` also commits to the same cause (§9). |

**As implemented.** A1–A9 pass, both without an LLM and from the cassette. Four details of the implementation:

- The confirmation rule groups the required PPE predictions by effect rule, so reading one channel is enough.
- R6 applies to port-level alarms only.
- The LLM proposer is an in-process tool loop, not a LangGraph subgraph.
- AMP_FAIL is documented for amplifier (OA) boards only. The walk considers it at `B.OA` and `A.OA`, and prunes both.

**Scoring.** `python -m diag_agent score [--no-llm] [--json FILE]` replays the 12 labelled incidents in `tests/diag_agent/fixtures/variants.db`, with cold episodic memory. On 22 December 2026, without the LLM: 9 of 12 correct commits, no wrong commit, and the truth in the 90% set for all 12.

## 9. Variants

Measured on 22 December 2026. Memory is warm unless the row says cold, and only the reference and the "Cold episodic" rows use the LLM cassette.

**The same fibre cut, under other conditions.** All of them commit FIBRE_CUT@span_OMS3_BC, 7.0 km from B.

| Variant | Option | Prior | Cycle 1 | At commit | NOTA | Check |
|---|---|---|---|---|---|---|
| Reference (§4) | — | .5398 | .98077 | .99723 | .00267 | PPE och_ch2 |
| No LLM | `--no-llm` | .5730 | .97938 | .99691 | .00297 | PPE och_ch2 |
| Cold episodic | `--cold` | .5800 | .98265 | .99748 | .00241 | PPE och_ch2 |
| Cold and no LLM | `--cold --no-llm` | .6500 | .98157 | .99713 | .00273 | PPE och_ch2 |
| Streamed PPE, no LLM | `--ppe streamed --no-llm` | .6725 | .99563 | .99563 (in cycle 1) | .00363 | none |
| Suppressed view, no LLM | `--view suppressed --incident 43 --no-llm` | .2470 | .97095 | .96459 | .03348 | PPE och_ch2 |

In the suppressed view the prior favours SPAN_LOSS_INCREASE (.2847), and winnowing corrects it in cycle 1.

**Other faults**, from `variants.db`, without the LLM:

| Incident | Fault | Committed | P | Check |
|---|---|---|---|---|
| 3 | `fiber_attenuation_high span_OMS3_BC` | SPAN_LOSS_INCREASE@span_OMS3_BC | .97079 | PPE och_ch2: a slope, not a step |
| 5 | `connector_dirty span_OMS3_BC` (6 dB) | CONNECTOR_DIRTY@span_OMS3_BC, 21.0 km from B | .99060 | PPE och_ch2: a soft step of −6.2 dB |
| 5, streamed PPE | the same | the same | .99017 | none |
| 19 | `board_power_off B.OTU` | BOARD_POWER_LOSS@B.OTU | .96204 | none |
| 21 | `board_power_off B.FIU` | BOARD_POWER_LOSS@B.FIU | .97254 | none |

- **Attenuation:** the fault is right, but the reported position (29.6 km) is 11.6 km from the labelled one.
- **Dirty connector:** this 6 dB fault raises one alarm, `BEFFEC_EXC`. A weaker one that raises no alarm would raise no incident in `on_demand` mode.
- **Board failures:** `test_variants.py` also covers both, with cold memory.

**Not measured.** Two faults at once, for example `trigger_multi` with `fiber_cut span_OMS3_BC` and `fan_failure E`, should give two incidents. There is no fixture or test for it.
