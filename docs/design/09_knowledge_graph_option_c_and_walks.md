# 09 — Knowledge Graph for Non-Physical Faults: Option C, the Walks, and Where Know-How Lives

**Status: implemented** (`kb-2026.12.0`). This document extends doc 03 (the graph) and doc 04 (the decision procedure) so that `diag_agent` can diagnose the non-physical test case of doc 08. It follows two notes by C. Janz (December 2026): *Entities, Attributes and the Walks of Diagnosis* and *Beyond Physical Faults*.

It settles three questions:

| Question | Answer | Section |
|---|---|---|
| How do alarms, log events, change records and device readings relate to the knowledge graph? | **Option C.** They stay in their stores and are bound to the graph by one shared application component, the *occurrence binder*. They are never attributes of a resource (Option A) and never nodes of the graph (Option B). | §2, §3 |
| What must be an entity, what can be an attribute, and what belongs on a relation? | The rules E1–E7, A1–A3 and P1–P4 of the note, applied item by item. | §4 |
| Where is know-how held: in the graph or in tools? | *What* can cause what, *what* each cause predicts, and *which* method obtains *which* observable at what cost are in the graph. *How* to run a method (commands, parse rules, classification) is in tools and versioned scripts. Each piece has one source of truth. | §5, §6 |

## 1. The graph has three schema layers

The layers are those of slide 6 of the IETF 127 deck. Each is one ontology file; together they form the named graph `g:ontology`.

| Layer | Prefix | File | What it holds |
|---|---|---|---|
| 0 | `onm:` | `ontology/onm-rfc9940.ttl` | The RFC 9940 terms and their relations: Resource, Characteristic, Value, Event, Condition, State, Occurrence, Fault, Problem, Cause, Incident, Symptom, Alarm, Alert. No fault knowledge. |
| 1 | `optx:` | `ontology/optx-optical.ttl` | The optical domain: network elements, boards, ports, spans, OTU pipes, tunnels, services, layers, conditions, alarm types. **New:** equipment types, software releases, management endpoints and systems, configuration items and intent statements, occurrence kinds, log event types. |
| 2 | `dx:` | `ontology/dx-diagnosis.ttl` | Diagnosis: fault modes, effects, location roles, cascade rules, checks, consistency rules, hypotheses, the tree. **New:** cause grades and cause links, expectations, observables, acquisition methods and their steps, known defects. |

Instances live in other named graphs: `g:kb/<release>` (documentation), `g:net/<topology>/<date>` (the network and its management plane), `g:intent/<topology>/<date>` (intended configuration), `g:incident/<no>` (closed incidents).

**How the layers are tied together.** A class of layer 1 or 2 relates to a layer-0 term in one of two ways:

- `rdfs:subClassOf`: its individuals *are* instances of the term. `optx:Port` is an `onm:Resource`; `optx:TraceMismatch` is an `onm:Condition`.
- `dx:kindOf` (new): its individuals are documented *kinds* of the term, that is, a vocabulary (rule E7). `dx:FaultMode dx:kindOf onm:Fault`: `FIBRE_CUT` is not a fault, it is a kind of fault, and a hypothesis asserts that a fault of that kind occurred. Likewise `optx:AlarmType` → `onm:Alarm`, `optx:LogEventType` → `onm:Event`, `optx:OccurrenceKind` → `onm:Occurrence`, `dx:Observable` → `onm:Characteristic`, `dx:Check` and `dx:AcquisitionMethod` → `onm:Detection`, `dx:KnownDefect` and `dx:CauseLink` → `onm:Cause`.

The GUI (doc 10) draws the three layers as bands and these two relations as the edges between them.

## 2. Three alternatives for occurrences, and why Option C

An *occurrence* is something the network reports at a time: an alarm, a PPE trace, a log line, a configuration-change record, an operator session, a controller job, a device reading. The note compares three ways to relate occurrences to the graph.

| | A: attribute of the resource | B: entity of the graph | **C: bound by the application** |
|---|---|---|---|
| Example | `B hasActiveReset true` | `log-4711 a SCC_RESET ; raisedOn B` in the graph | Record `log:B:2026-12-10T09:28:07Z:SCC_RESET` in the device's syslog; the binder ties it to entity `B` and type `kb:LE_SCC_RESET` |
| A walk can start at an occurrence | No | Yes | Yes, once bound |
| Occurrence has an identity; evidence cites its record | No | Yes | Yes |
| Meaning through linked types | No | Yes | Yes |
| Extra machinery | None | A mapping per kind of occurrence, a virtual layer | Binding code in the application |

**Option A is not used anywhere.** An attribute has no identity, so the ledger could not count an item once, an answer could not cite its record, and two resets on one element would be one value.

**Option B is not used.** Its prerequisites (virtual-graph tooling, time-bounded queries into the stores fast enough for walks) are not present in the test bed, and its benefits (identity shared across tools, walks *through* occurrences across time) are not needed by a self-contained diagnosis.

**Option C is used for every kind of occurrence.** The conditions the note gives for C all hold here:

| Condition | In `diag_agent` |
|---|---|
| C1 Self-contained: each question is answered within a time window, and anything durable is written back by a lifecycle process | A diagnosis reads the alarm window and a 15-minute change window. At closure the incident graph is written back and **cites the record identities** (`dx:citesRecord`). |
| C2 One consumer per binding | One agent. And there is one binder, not one per tool (§3). |
| C3 Walks only start at occurrences and check against them | Walks start at the symptom's resource and at the alarm's type, and predictions are checked against occurrences. No walk passes *through* an occurrence. |

The note also says how to build C so that a later move to B is cheap. Both of its provisions are implemented: record identities come from the stores, and the binding is in one shared component.

## 3. The occurrence binder

`diag_agent/environment/binding/binder.py`. Every occurrence reaches working memory through it, in this form:

```
{ occ_id:   the store's own record identity          "chg:B:20387"
  occ_kind: one of the optx:OccurrenceKind keys      "config-change"
  type:     a vocabulary entity of the graph         CONFIG_COMMIT  (kb:LE_CONFIG_COMMIT)
  entity:   the graph entity it concerns, at grain   "B.OTU.line_to_C"
  t_event, t_arrival: the two clocks                 when it happened; when it could be read
  attrs:    parsed fields                            {origin: "netconf:ctrl-01 job-8112", items: {...}}
  resolved: false if the entity is not in the graph  (kept and reported: it is evidence in itself) }
```

What the graph holds about occurrences is only what the binder needs: the **kinds** (`optx:OccurrenceKind`), not the occurrences.

| Kind | Store | Record identity | Grain | Typed by | Arrival | Would meet B1–B5 in production |
|---|---|---|---|---|---|---|
| `alarm` | data lake | `alm-<incident>-<row>` | Port | `optx:AlarmType` | stream | B1 B2 B3 B5 |
| `ppe` | data lake (series; samples stay in the store, rule P4) | `ppe-<incident>-<och>-<trace>` | OCh | — | on demand | series only |
| `log-event` | device syslog | `log:<ne>:<time>:<event-type>` | NE | `optx:LogEventType` | on demand | B1 B3 |
| `config-change` | device change log | `chg:<ne>:<sequence>` | Port | `optx:LogEventType` | on demand | B1 B2 B5 |
| `session` | data lake (AAA) | `aaa-<incident>-<row>` | NE | `optx:LogEventType` | stream | B2 |
| `controller-job` | data lake | `job-<incident>-<row>` | NE | `optx:LogEventType` | stream | B2 |
| `controller-action` | controller action log | `act:<controller>:<row>` | NE | `optx:LogEventType` | on demand | B1 B5 |
| `device-reading` | case evidence | `read:<observable>:<target>@<time>` | Port | `dx:Observable` | on demand | none |

The last column records the note's "expect a mixed result": in a production network alarms and change records would move into the map, and readings made inside one case would not.

**Rules the binder enforces.**

1. Every read names an entity or a scope, and a time window. Nothing recorded after the agent clock is returned.
2. A record that resolves to no entity is kept, flagged `resolved: false`, and listed in `binder.unresolved`.
3. Streamed kinds come from the substrate (`alarms_until`, `context`). On-demand kinds are bound by `bind(...)` when an acquisition method returns them (§5).
4. **Completeness is declared per source** (`dx:CompletenessDeclaration` with `dx:aboutSource`): the change log and the syslog are complete; AAA sessions are not (a console session may bypass AAA). Absence counts as evidence only where the source is complete over the window (doc 04, `T_occ`).

**Write-back at closure.** `g:incident/<no>` holds the RFC 9940 interpretation of the closed incident. Each `onm:Symptom` and the incident itself carry `dx:citesRecord "<occ_id>"` for the alarms, log events, change records and readings they rest on, and each cause of the chain is an `onm:Cause`. This is the only place where occurrences leave a trace in the graph, and it is a citation, not a copy.

## 4. Entity, attribute, or property of a relation

The note's decision procedure, applied to what was added.

| Item | Verdict | Rules | In the graph |
|---|---|---|---|
| Alarm, log event, change record, session, reading | Occurrence with identity, **outside** the map | E1, E4; Option C | Bound by the binder; kinds only in the graph |
| Alarm type, log event type | Entity (vocabulary) | E3, E7 | `optx:AlarmType`, `optx:LogEventType` |
| Log pattern, command text, parse rule | Attribute, read in place | A1–A3 | `optx:logPattern` on the event type; commands in the method's script |
| Probable cause of an alarm | Relation, reified | P1, P2 | `dx:ProbableCause` (`dx:ofAlarmType`, `dx:namesMode`); `dx:possibleCause` is the derived shortcut |
| "Mode X can be caused by mode Y" | Relation, reified, with qualifiers on it | P1, P2 | `dx:CauseLink`: `dx:effectMode`, `dx:causeMode`, `dx:whereRole` (a named walk), `dx:share` (a rate), `dx:linkKind` |
| "Mode X predicts answer A of check C" | Relation, reified | P1 | `dx:Expectation`: `dx:onCheck`, `dx:targetFrom`, `dx:targetRole`, `dx:answer`, `dx:strength`, `dx:conclusive` |
| Where a cause or a check target lies | Vocabulary entity naming a walk | E3, E7 | `dx:LocationRole` with a SPARQL walk pattern: `PEER_TX_PORT`, `PEER_RX_PORT`, `NE_OF`, `BOARD_OF`, `SCC_OF_NE` |
| Software release, equipment type | Entity | E2, E3 | `optx:SoftwareRelease` (`optx:supersedes`), `optx:EquipmentType` |
| The release an element runs | Two claims: the map's (`optx:runsRelease`, from inventory) and the device's (a reading, an occurrence) | E4 | Neither is assumed true; the reading is used when there is one |
| Known defect | Entity | E3 | `dx:KnownDefect`: `dx:affectsRelease`, `dx:fixedIn`, `dx:showsAs` |
| Intended value of a configuration item | Entity: statements are made about it | E4, P3 | `optx:IntentStatement` with `optx:intentFrom` / `optx:intentTo` and `optx:setBy`; earlier statements are kept |
| Running value on the device | A reading (occurrence) | Option C | Never written into the map |
| Observable | Entity: shared by checks, methods and expectations | E2, E3 | `dx:Observable` |
| Acquisition method | Entity: reused, carries cost and risk, versioned | E2, E4, E6 | `dx:AcquisitionMethod` |
| Step of a linear method | Attribute of the method (no walk passes through it) | A1–A3 | In the script file only |
| Step of a branching method | Entity | E1 | `dx:MethodStep`, with reified `dx:Outcome` branches (`dx:outcomeWhen`, `dx:nextStep`, `dx:givesAnswer`) |
| Management endpoint | Entity; the credential is a reference, never a value | E3 | `optx:ManagementEndpoint` with `optx:credentialsRef "vault:…"` |
| Grade of a cause, completeness of a refinement | Attribute or vocabulary link on the mode | A1; E7 | `dx:grade`, `dx:refinementComplete` |

**The map's configuration is a claim.** A misconfiguration is exactly a divergence between the map and the device. The intent is therefore held bitemporally and read *as of* a time (`sem.intent(resource, item, as_of)`), and the classifier compares a reading with the intent at the time of the reading. The observation that the value transmitted by `B.OTU.line_to_C` equals the value intended *until* 2026-12-07 is such a read, and it is what points to a restore (doc 08 §4.6).

## 5. The walks

Table 1 of the note lists the walks of diagnosis. This table gives each walk's path and where it is implemented. The first five existed; the last four are new.

| Walk | Path over the graph | Code |
|---|---|---|
| Case framing | Symptom resource → OTU link → ODU tunnels → services; shared elements; quiet instruments | `reasoning/framer.py` |
| Abduction | Symptom resource ←(effect role)— candidate location; mode `dx:appliesTo` its class; forward through effects and cascade rules | `lines/walk.py`, `propagator.py` |
| Alarm correlation | Alarm type —`dx:possibleCause`→ fault mode | `lines/correlation.py` |
| Grounding | Frame anchor —(location term)→ resource | `store.resolve_location` |
| Analogy | Past episode → conclusion relation → current frame | `lines/analogy.py` |
| **Cause walk** | Leader's mode —`dx:CauseLink`→ cause mode; leader's location —`dx:whereRole`→ cause location | `lines/refine.py: cause_walk` |
| **Change correlation** | Bound occurrence → its type —`dx:canCause`→ mode (or a descendant by cause links) at the occurrence's element | `lines/refine.py: change_correlation` |
| **Release to defect** | Element → release (as read) ←`dx:affectsRelease`— defect —`dx:showsAs`→ mode | `lines/refine.py: release_defect` |
| **Acquisition** | Target —`NE_OF`→ element —`optx:hasType`→ type; element —`optx:reachableVia`→ endpoint; check —`dx:observes`→ observable —`dx:acquiredBy`→ method —`dx:appliesToType`→ type; method —`dx:validFromRelease`→ release | `grounding/acquisition.py: walk` |

Every walk records the edges it followed. They are stored on the tree nodes (`detail.walk`), which is how the GUI can replay the walk of each step on the graph, and how a client can check that a proposed cause was *reached* and not invented.

**The LLM is guarded by the walk, as before.** In a refinement pass the LLM line (`lines/llm_refiner.py`, prompt `refiner.v3.md`) may weigh only the candidates the cause walk reached. A key it invents is rejected, its mass goes to the residual, and a `pruned` node records it. It sees parsed evidence, never raw device output, and never the ledger. The prompt keeps findings (device readings) apart from context (sessions and jobs near onset, not yet checked for whether they changed the affected resource), and lists the checks not run yet as unknown. It cannot issue a command: commands exist only as scripts of catalogued methods.

## 6. Where know-how lives

The note separates two kinds of know-how. Both are split between the graph and tools along the same line: **the graph holds what something else must reason about or find; a tool holds what only an executor needs.**

### 6.1 Diagnostic know-how: which check next

No decision tree is stored. The graph holds the ingredients, and generation, winnowing and the ledger compose the procedure for each case (doc 04).

| In the graph (`kb-nonphysical.ttl`) | In tools |
|---|---|
| Fault modes with `dx:grade` (Manifestation, Mechanism, Root) and `dx:faultClass` | The refinement pass and the mass split (`nodes.py: refine`) |
| Cause links: which mode lies behind which, where, with what share | The four refinement lines and their pooling (`lines/refine.py`) |
| Expectations: what each mode predicts each check would answer | The terms `T_check`, `T_occ`, `T_pop` (`reasoning/acq.py`) |
| Background rates of occurrences; completeness of sources | The advisor: expected bits per hour (`reasoning/advisor.py`) |
| Known defects and the releases they affect | — |

The procedure the agent follows in doc 08 is not written anywhere. At closure the decision view of the tree is the candidate `dx:Procedure`, to be reviewed by a human before it becomes knowledge.

### 6.2 Acquisition know-how: how to obtain one observable

| In the graph | In the script (`procedural_memory/grounding/methods/*.yaml`) | In Python tools |
|---|---|---|
| `dx:Observable`, `dx:AcquisitionMethod` and the link between them | The ordered commands of the method, with their templates | `Acquisition`: runs a script through `DeviceAccess` |
| What a method applies to (`dx:appliesToType`) and from which release (`dx:validFromRelease`) | Which parser reads each output | `parsers.py`: text → fields |
| Cost and risk: `dx:minutes`, `dx:stateChanging`, `dx:needsApproval`, `dx:serviceRisk` | For a branching method: the conditions and the next step | `classify.py`: fields + the map → an answer class |
| `dx:script` and `dx:scriptVersion`: a *reference* to the script | — | `binder.bind`: every record read becomes an occurrence |
| For a branching method: its steps and outcomes as entities | — | — |

**One source of truth.** The script file is the only definition of a method's steps. For a branching method, the `dx:MethodStep` and `dx:Outcome` nodes are *generated* from the script when the KB is built (`loaders/mgmt_to_rdf.py: method_step_graph`), so the graph cannot drift from it. The log patterns are the other way round: they are defined on the `optx:LogEventType` entities, and the syslog parser reads them from the graph.

| Check | Observable | Method | Shape | Term |
|---|---|---|---|---|
| `CHK_OH_READ` | `otu-overhead` | `M-OH-CLI` | linear (read, wait 10 s, read) | `T_check` |
| `CHK_CHANGE_LOG` | `config-change-events` | `M-CHGLOG-CLI` | linear | `T_occ` |
| `CHK_CTRL_ACTION_LOG` | `controller-actions` | `M-CTRL-API` | linear (HTTPS to the controller) | `T_occ` |
| `CHK_SYSLOG_SEARCH` | `restart-events` | `M-SYSLOG-CLI` | linear | `T_occ` |
| `CHK_DB_BACKUP_STATUS` | `db-backup-health` | `M-DBBK-CLI` | **branching**, three steps | `T_check` |
| `CHK_POPULATION` | `defect-population` | `M-POP` | one session per element | `T_pop` |
| `CHK_CONFIG_COMPARE` | `config-drift` | `M-CFGCMP-CLI` | linear | none (verification) |
| (session open) | `software-release` | `M-VERSION-CLI` | linear | — |

### 6.3 Device access and its guardrails

`diag_agent/environment/mgmt/device_access.py` is the only path to a device or a management system.

| Risk | Guard |
|---|---|
| A command changes the network | Allowlist: only `display …` commands leave the agent. A method with `dx:stateChanging true` would need an approval through `interrupt()`; none exists yet. |
| The LLM runs a command | It cannot. The orchestrator chooses among the advisor's top three actions; the proposer and the refiner only weigh candidates. |
| Credentials leak | The graph holds `optx:credentialsRef`. It is resolved inside `DeviceAccess` and never returned, logged, stored or sent to an LLM. |
| Time travel in a replay | Every call carries the agent clock; the mock devices return nothing recorded after it. |
| Ground-truth leakage | The agent never reads the management tables directly and never reads `mgmt_labels`. Every device access is logged with its component (test B10). |
| A method used on a release it is not valid for | The release is read from the device when the session opens and checked against `dx:validFromRelease`. |

## 7. Extensions to the decision procedure

Doc 04 stands. Four rules are added; doc 08 shows them at work.

### 7.1 Cause grades and the chain

Each fault mode has a `dx:grade`. Absent means `Root`, so every physical mode of `kb-2026.11` is unchanged. When the leader holds the commit rule but is not a root cause, the agent records it in the **chain** and goes deeper. The answer is the whole chain: what to correct now, and what to fix so that it does not recur.

```
CONFIG_MISMATCH ─refines (complete)─► OH_EXPECT_MISSET ─causes─► CFG_MANUAL_CHANGE, CTRL_MISPROVISION, CFG_REVERT_ON_RESET
                                      OH_TX_WRONG ──────causes─► CFG_MANUAL_CHANGE, CTRL_MISPROVISION, BOARD_REPLACED_UNPROVISIONED,
                                      MISCONNECTION                CFG_REVERT_ON_RESET ─causes─► SW_DB_BACKUP_STALL (KD-0417),
                                      OTU_RX_OH_FAULT                                             SCC_FLASH_FAULT, AUTO_BACKUP_DISABLED
```

### 7.2 The refinement pass

`decide` returns `REFINE` when all of these hold: the commit rule holds; the leader's grade is not `Root`; the leader has cause links; a device can be reached and at least one expectation of a candidate cause can be tested; fewer than `advisor.max_refines` (4) passes have been made.

1. **Generate.** Four lines weigh the candidates: the cause walk, change correlation, intent against state, release to defect, plus the LLM refiner if an LLM is configured. A line with nothing to say abstains.
2. **Split.** The leader's mass is divided among the candidates by the pooled distribution.
   - If the leader's cause links are declared complete (`dx:refinementComplete true`: its refinements partition it), the candidates share all of its mass and the leader leaves the hypothesis set.
   - Otherwise the pooled residual stays on the leader as **"cause not documented"** (`H°`). It predicts nothing at the next grade, so it can be refuted only by a found occurrence, a conclusive observation or population evidence.
3. **Inherit.** A candidate is judged on the alarms exactly as the hypothesis it refines (`eval_as`), and it inherits its ancestors' expectations. No evidence is counted again.
4. **Report.** An `updated` notification carries the leader as the interim probable cause, with `decision: refining` (doc 06).

Once refining has begun, the agent does not widen again. If no admissible check can separate the candidates, it **collapses** them back into the leader and commits at the grade reached, marked "cause not determined". The scorer counts that as *partial*, not wrong.

### 7.3 Terms on acquired evidence

| Term | Evidence | Rule |
|---|---|---|
| `T_check` (tau of the check) | A state read | −8 if the predicted class differs; 0 otherwise or where the hypothesis predicts nothing. If the answer is a `dx:conclusive` expectation of some hypothesis (it observes the cause itself: bad blocks, backup switched off), "cause not documented" gets −8. NOTA neutral. |
| `T_occ` (tau 1.0) | A typed occurrence searched for over a window | **Found:** requires it, 0; predicts another class, −8; does not predict it, `ln(rate × window)`, the chance of a coincidence, clipped at −8; NOTA −2. **Not found:** requires it, −8, *only if the source is complete over the window*, otherwise the term is declined; others 0; NOTA neutral. |
| `T_pop` (tau 0.7) | A defect signature across a release | On another element of the release and on none outside it: the mode that names the defect 0, every other −4, NOTA −2. Found nowhere else: declined. |

The advisor predicts answers from the same expectations, so its bits and the ledger's terms cannot disagree: a hypothesis that does not predict an occurrence is taken to predict "not found".

### 7.4 Verification

After the commit, a check of kind `scope` that the chain predicts is run once (`verify_check`). In doc 08 this is `CHK_CONFIG_COMPARE`: the mechanism predicts that every item committed after the backup date has reverted, and nothing else. The drifted items become the repair scope in the resolve advice.

## 8. The management plane of the test bed

The simulator gains a management plane (`simulator/simulator/mgmt_plane.py`, `ne_shell.py`). It adds no alarm and changes no existing fault.

| Piece | What it is |
|---|---|
| `data/yang/intent.json` | The intended configuration of the lab mesh with validity intervals and provenance (`tools/make_intent.py`). Loaded into `g:intent`. |
| `mgmt_ne_state` | Per incident and NE: release, running configuration, backup status, flash health, processes. |
| `mgmt_records` | Time-stamped records by store: `syslog`, `change_log` (on the device), `ctrl_action` (in the controller), `aaa`, `ctrl_job` (feeds into the data lake). |
| `mgmt_labels` | The planted cause chain. Read only by the scorer. |
| `NeShell` | Mock devices: answers `display version`, `display otu-overhead`, `display config-change-log`, `display logbuffer`, `display database backup-status`, `display flash health`, `display process`, `display current-configuration`. The syntax is the emulator's own. |
| `ControllerApi`, `LakeFeeds` | The controller's action log; the AAA and job feeds. |
| Injection | `POST /api/trigger` with `"cause"` and `"cause_args"` beside a `config_mismatch`; or `tools/make_fixtures.py nonphysical`. |

Causes that can be planted: `stale_restore` (`kd0417`, `flash_fault`, `backup_disabled`), `far_end_manual`, `far_end_controller`, `near_end_expected`; option `log_gap` breaks the change log's sequence.

## 9. Package map

```
diag_agent/
  environment/binding/binder.py           the occurrence binder (Option C)
  environment/mgmt/device_access.py       read-only, allowlisted, logged access to devices and the controller
  procedural_memory/grounding/
    acquisition.py                        the acquisition walk and the method executor
    parsers.py  classify.py               text -> fields -> answer class
    methods/*.yaml                        method scripts (one source of truth)
  procedural_memory/reasoning/
    acq.py                                expectations, T_check / T_occ / T_pop
    lines/refine.py  lines/llm_refiner.py the refinement lines
  procedural_memory/prompts/refiner.v3.md  interpreter.v3.md
  semantic_memory/
    ontology/optx-optical.ttl  dx-diagnosis.ttl     schema additions (layers 1 and 2)
    kb/kb-nonphysical.ttl                           modes, cause links, checks, observables, methods, event types
    kb/kb-upgrade.ttl                               the same for a rolled-back software upgrade; incomplete on purpose
    loaders/mgmt_to_rdf.py                          management facts, intent, method steps, reified probable causes
  ui/                                     the GUI (doc 10)
simulator/simulator/mgmt_plane.py  ne_shell.py
tools/make_intent.py  tools/make_fixtures.py nonphysical
tests/diag_agent/test_nonphysical.py  scenarios/stale_restore_b.yaml  fixtures/nonphysical.db
```

The ontology and KB files under `diag_agent/semantic_memory/` are the source of truth. The copies under `docs/design/ontology/` are for reading only. The three `kb-*.ttl` files and `onm-rfc9940.ttl` are identical to the package files; `optx-optical.ttl` and `dx-diagnosis.ttl` are earlier design-time versions.

A log check needs no classifier of its own: a method script with `classify: log_class` lists `answers` as pairs of event type and answer class, and the first type found decides. Lines that match no event type are counted in the answer ("5 log line(s) not recognised"), and their text is kept in the step trace.

**When the root cause is not documented.** If the committed answer is not a root cause and the graph holds no cause behind it, the report says "ROOT CAUSE NOT DOCUMENTED" and lists the unrecognised lines. If `interpreter.enabled` is set, the LLM (`lines/llm_interpreter.py`, prompt `interpreter.v3.md`) then reads those lines and may propose up to two provisional causes. Each must quote its line word for word or it is rejected. A provisional cause never enters the ledger, is never committed; a read-only check may test it (doc 11). This is the only place where the LLM sees raw device output. False leads do occur: in the upgrade test, about half of the runs without a real clue produced one.

**Read-only checks first.** Before a service-interrupting check, the agent refines any live hypothesis (P at least `gate_p`) whose documented causes a read-only check can test (`advisor.read_only_first`).

**Events that are themselves a cause.** If a hypothesis expects an occurrence as a `dx:conclusive` answer and it is seen, NOTA is charged the same coincidence as the other hypotheses, not the usual -2.

## 10. What is not done

- **No state-changing method.** The graph can describe one (`dx:stateChanging`, `dx:needsApproval`), and the allowlist would refuse it. Approval through `interrupt()` and its cost in the advisor are not implemented.
- **No Option B.** No occurrence is mapped into the graph, virtually or otherwise. The binder is where that mapping would be made.
- **Analogy stops at the first grade.** An episode stores the whole chain, but the analogy line proposes only the first-pass mode. The refinement lines do not use past episodes.
- **Shares are hand-set.** The `dx:share` values on the cause links and the residuals of the refinement lines were chosen by hand and should be set from scored runs.
- **`MISCONNECTION` and `OTU_RX_OH_FAULT` cannot be planted.** They are documented and weighed, and the classifier recognises their answers, but the simulator has no cause that produces them.
