# 10 — GUI: the Diagnosis Procedure Step by Step, and the Three-Layer Knowledge Graph

**Status: implemented** (`diag_agent/ui/`). The GUI is served by the Incident Server: `diag-agent serve`, then open `http://127.0.0.1:8040/ui/`. It has no build step and no external dependency: three static files (HTML, CSS, vanilla JavaScript with SVG) and a small JSON API.

It answers two questions an operator or a reviewer asks of an agentic diagnosis:

1. **What did the agent do, in what order, and why?** The stored diagnosis tree is played back step by step.
2. **What knowledge did each step use?** Each step's walk is drawn on the knowledge graph, which is shown in its three schema layers, with the occurrences the step read drawn *outside* the graph.

## 1. Layout

```
┌──────────────────────────────────────────────────────────────────────────────────────────────┐
│ Incident [1001 · Trace mismatch … ▾]   Replay [stale restore b ▾] unreachable [ ] □ LLM [Run] │
├──────────────────────────────────────────────────────────────────────────────────────────────┤
│ ⏮ ◀ ▶play ▶ ⏭  ──●────────  step 14 / 24   Q [check] CHK_SYSLOG_SEARCH(B) via M-SYSLOG-CLI … │
├───────────────┬───────────────────────────────────────────────────────┬──────────────────────┤
│ Steps         │ [Diagnosis tree] [Knowledge graph] [Schema] [Notifs]   │ Incident             │
│ ▣ Frame       │                                                        │  cause chain, advice │
│ ✚ Generate    │   the tree as it stood at this step                    │ Step                 │
│ ⚖ Winnow      │   — or —                                               │  ledger bars         │
│ ↻ Refine 1    │   the graph in bands: layer 0, 1, 2, occurrences,      │  lines, terms, check │
│ 🔍 Check …    │   with this step's walk highlighted                    │  device session      │
│ …             │                                                        │ Node (on click)      │
└───────────────┴───────────────────────────────────────────────────────┴──────────────────────┘
```

| Area | Content |
|---|---|
| Header | Choose a stored incident, or replay a scenario or a fixture incident into the server. `unreachable` lists NEs that cannot be reached in that replay (to see the "cause not determined" path). `LLM` uses the configured profile; otherwise the run is deterministic. |
| Player | First, previous, play/pause, next, last, a slider. The arrow keys step. |
| Steps (left) | One row per step, with the agent clock and the leader's probability (or the check's answer). Notifications sent at that step are marked ✉. |
| Centre | Four tabs (§2–§4). |
| Inspector (right) | The incident summary; the detail of the current step; and the detail of whatever tree node or graph node was clicked. |

## 2. Steps and the diagnosis tree

`ui/steps.py` reads the stored tree back as steps. A step groups the tree nodes that belong together:

| Step kind | Tree nodes | Inspector shows |
|---|---|---|
| Frame | `frame` | Onset, symptoms, services, the occurrences in the change window |
| Generate | `generate`, `hypothesis`, `pruned`, `analogy` of the first pass | A table of lines against hypotheses, the pooled prior, pruned candidates |
| Winnow | `evaluate`, `question`, `synthesis` | Questions already answered; the likelihood terms in nats; the ledger |
| Refine | The `refine` decision and its `generate`, `hypothesis`, `pruned` nodes | Why the leader is not a root cause; lines against candidates; the split of the leader's mass |
| Check | `check` and its `answer` nodes | Bits, effort, alternatives; what each hypothesis expects; the answer classes; **the read-only device session** (commands, output, branch taken); parsed fields; occurrences bound |
| Commit / decision | `decision` | The commit rule, test by test; the narration |
| Verify | `verify` | The prediction verified; the session; the repair scope |

**Diagnosis tree tab.** The tree is drawn as an outline, as it stood when the current step ended: nodes created later are hidden, a check not yet answered shows as running, and a branch not taken is dashed. The nodes of the current step are highlighted. *Trace view* shows every node, not only the decision view. Clicking a node shows its full `detail`.

**Notifications tab.** Every `ietf-incident` notification of the incident, with its payload.

## 3. The knowledge graph of an incident

**Knowledge graph tab.** `ui/steps.py: _graph` builds the part of the graph this diagnosis touched, and `static/graph.js` draws it in four horizontal bands:

| Band | Content | In the graph? |
|---|---|---|
| Layer 0 — RFC 9940 terms | The terms the nodes below map to, and the relations among those terms | Yes (`g:ontology`) |
| Layer 1 — Optical domain | Services, NEs, boards, ports, OTU links, management endpoints, the controller, equipment types, releases, conditions, alarm types, log event types, occurrence kinds | Yes (`g:net`, `g:kb`) |
| Layer 2 — Diagnosis | Fault modes with their cause links, known defects, checks, observables, acquisition methods, method steps | Yes (`g:kb`) |
| Occurrences | Alarm groups, sessions, controller jobs, device readings, change records, log events | **No.** Option C: they are records in their stores, bound by the application |

Within a band, nodes are grouped by class. Edges:

| Edge | Meaning |
|---|---|
| Grey | A triple between two shown nodes |
| Dark red | A cause link, drawn as one edge with its qualifiers (where, share) |
| Dotted grey | "is a" or "kind of": the RFC 9940 term a node maps to |
| Dashed purple | A **binding**: occurrence → the entity it concerns, its type, its kind |
| **Orange, with arrow and label** | **The walk of the current step** |
| Dashed violet | A hypothesis: mode "at" location |

As the player moves, the nodes and edges of the step's walk are highlighted and the rest is dimmed (`show whole graph` turns dimming off). For example, at the step `Check CHK_SYSLOG_SEARCH(B)` the highlight runs: `kb:CFG_REVERT_ON_RESET` —expects "reset+restore"→ `kb:CHK_SYSLOG_SEARCH` —observes→ `kb:OBS_RESTART_EVENTS` —acquiredBy→ `kb:M_SYSLOG_CLI` —appliesToType→ `kb:ET_OSN9800` ←hasType— `B` —reachableVia→ `mgmt-B`; and in the bottom band the three log events found, bound to `B` and `B.OTU.line_to_C` and typed by `kb:LE_SCC_RESET`, `kb:LE_CFG_RESTORE`, `kb:LE_OH_APPLY`.

Clicking a graph node shows its types, named graph, attributes and relations (`GET /diag/v1/kg/node`). *Show its neighbours* adds them to the picture, so the graph can be explored beyond the incident. Clicking an occurrence shows its record identity and bindings, and says that it is not a node of the graph. The search box finds a node by id in the picture, or else in the whole graph.

## 4. The schema in three layers

**Schema tab.** Every class of `g:ontology`, in three bands by namespace (`onm:`, `optx:`, `dx:`), grouped by the RFC 9940 term it specialises or holds the kinds of. Edges are `rdfs:subClassOf`, `dx:kindOf` and object properties (domain → range). The legend lists the named graphs with their triple counts and repeats that occurrences are not in the graph.

## 5. API

All under the Incident Server. Read-only except `run`.

| Method and path | Returns |
|---|---|
| `GET /ui/` | The page |
| `GET /diag/v1/ui/incidents` | Incidents in the store |
| `GET /diag/v1/ui/incidents/{no}/steps` | `incident`, `steps` (with `posterior`, `detail`, `focus`, `tree_upto`), `tree`, `graph` (nodes with `layer` and `category`, edges), `layers`, `notifications` |
| `GET /diag/v1/ui/catalogue` | Scenarios and fixture incidents that can be replayed |
| `POST /diag/v1/ui/run` `{target, llm, unreachable}` | Replays one incident into the server's store; returns its incident number |
| `GET /diag/v1/kg/schema` | Classes by layer, schema edges, named graphs, occurrence kinds |
| `GET /diag/v1/kg/node?id=` | One node: types, layer, attributes, relations in and out |
| `POST /diag/v1/kg/subgraph` `{ids}` | The nodes, every triple between them, and their RFC 9940 terms |
| `GET /diag/v1/kg/search?q=` | Nodes whose id contains `q` |

Node ids are a YANG id for a resource (`B.OTU.line_to_C`), a qualified name for schema and KB terms (`kb:OH_TX_WRONG`, `optx:Port`), and `occ:<record id>` for an occurrence.

`diag-agent serve --no-ui` leaves the GUI unmounted.

## 6. Limits

- **Playback, not live stepping.** The GUI plays a finished diagnosis from the store. A replay takes a few seconds without an LLM, so *Run* then *play* serves as a step-through. The existing SSE streams (`/diag/v1/incidents/{no}/stream`) are not consumed by the page.
- **Layout is by band and class, not by topology.** It keeps the layers legible; it does not draw the network as a map.
- **No authentication of its own.** The `ui` and `kg` routes are not behind the bearer tokens of the RESTCONF routes, and `run` starts a replay. Bind the server to localhost, or use `--no-ui`.
- **Tested without a browser.** The page was exercised under jsdom (every step of both scenarios, all tabs, node inspection, neighbour expansion) and its SVG was rendered to an image for inspection. It has not been checked in the common browsers.
