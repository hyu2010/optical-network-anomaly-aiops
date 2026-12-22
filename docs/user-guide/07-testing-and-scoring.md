# 7. Testing, scoring and fixtures

## 7.1 Run the test suite

From the repository root:

```bash
.venv/bin/python -m pytest -q
```

| Suite | What it covers |
|---|---|
| `test_units.py` | Frame / PPE classification, mutual information, synthesis, pooling, narrator validation, tree renderers |
| `test_fiber_cut.py` | Acceptance criteria A1–A9 of design document 07, both without an LLM and from the recorded cassette |
| `test_variants.py` | All 12 labelled variants: no wrong commit, accuracy floor, KB conformance of the fibre cut |
| `test_incident_api.py` | RESTCONF data, RPC errors, tree and ledger HTTP endpoints |
| `test_ownership.py` | Each LangGraph node writes only the state slots it owns |
| `test_nonphysical.py` | Acceptance criteria B1–B12 of design document 08, the seven planted causes, the unreachable-device cases, the acquisition walk, the sections of the refiner prompt |
| `test_upgrade_kb.py` | The software-upgrade knowledge, including the cause that is left out on purpose, and the generic log classifier |
| `test_interpreter.py` | Provisional causes must quote their log line; read-only checks go before service-interrupting ones |
| `test_leads.py` | Testing a lead against the mocked alarm history, and its approval or rejection |
| `test_live_llm.py` | Three tests against the real LLM endpoint (skipped unless `DIAG_LIVE_LLM=1`) |

A healthy offline run reports `82 passed, 3 skipped` in about 90 s. The three skipped tests are the live LLM tests.

### Live LLM tests: `DIAG_LIVE_LLM=1`

Every other test is offline: it runs without an LLM or from the recorded cassette. The tests in `test_live_llm.py` call the real endpoint, so they cost tokens and need network access. They are therefore **opt-in**: they run only when the environment variable `DIAG_LIVE_LLM` is set to exactly `1`.

```bash
# all three live tests
DIAG_LIVE_LLM=1 .venv/bin/python -m pytest -q -m live

# one of them
DIAG_LIVE_LLM=1 .venv/bin/python -m pytest -q tests/diag_agent/test_live_llm.py::test_live_stale_restore
```

| Test | What it does | LLM calls | Time |
|---|---|---|---|
| `test_live_endpoint_answers_json` | Sends one tiny JSON request; checks the reply and that the key is not in it | 1 | 1–2 s |
| `test_live_fibre_cut` | Runs the fibre-cut scenario with the LLM proposer, orchestrator and narrator; must commit `FIBRE_CUT @ span_OMS3_BC` | about 5 (about 15k tokens) | 20–40 s |
| `test_live_stale_restore` | Runs the non-physical scenario with the LLM proposer and refiner; must commit `SW_DB_BACKUP_STALL @ B.SCC` with the full chain; checks that the refiner weighed only candidates reached by the cause walk, and that no key or credentials reference is in the tree | about 12 (21k tokens or more) | 1.5–3 min |

How the switch behaves:

| Situation | Result |
|---|---|
| `DIAG_LIVE_LLM` unset, or any value other than `1` | The three tests are **skipped** ("set DIAG_LIVE_LLM=1 to call the real endpoint"). This is the default, including in a plain `pytest -q`. |
| `DIAG_LIVE_LLM=1`, but no endpoint, model or key configured | Skipped ("no LLM endpoint configured in .env") |
| `DIAG_LIVE_LLM=1` and an endpoint configured | The tests run against it |
| `-m live` without `DIAG_LIVE_LLM=1` | Selects the three tests, and all three are skipped |
| `-m "not live"` | Deselects them altogether |

Things to know:

- **Which endpoint.** The tests use the profile selected by `llm.profile` in `config/diag_agent.yaml` (default `env`), that is, `VLLM_API_BASE`, `VLLM_MODEL` and `VLLM_API_KEY` from `.env` (guide 4). To test another profile, override it for the run: `DIAG__LLM__PROFILE=local_vllm DIAG_LIVE_LLM=1 … pytest -m live`.
- **No cache.** The live tests run with the LLM cache off: every run makes real calls, and nothing is written to the cassette or to `data/diag_agent/llm_cache.sqlite`. They do not repair a stale cassette; for that, see the end of §7.6.
- **The key is never printed.** It is read from `.env` by the settings loader, redacted in every log line, and the tests assert that it does not appear in a reply or in the diagnosis tree.
- **Answers vary.** A live model is not deterministic, so the tests assert the committed cause and the guardrails, not probabilities. The ledger, not the LLM, decides: both scenarios commit the same cause with and without an LLM.
- **It only affects pytest.** `DIAG_LIVE_LLM` is not read by `replay`, `score` or `serve`. Those use the LLM whenever a profile is configured, unless `--no-llm` or `FMA_NO_LLM=1` is given. `llm-check` is the quickest way to see whether the endpoint answers at all.

## 7.2 Score many incidents

```bash
# Deterministic lines only (no network)
.venv/bin/python -m diag_agent score --no-llm

# With the configured LLM (uses the cache under data/diag_agent/llm_cache.sqlite)
.venv/bin/python -m diag_agent score --json /tmp/scores.json
```

```text
✔ #1   fiber_cut              -> commit    FIBRE_CUT @ span_OMS3_BC P 0.997  checks 1
✔ #3   fiber_attenuation_high -> commit    SPAN_LOSS_INCREASE @ span_OMS3_BC P 0.977  checks 1
✔ #5   connector_dirty        -> commit    CONNECTOR_DIRTY @ span_OMS3_BC P 0.994  checks 1
~ #7   b1_exc_high            -> idk       FEC_DEGRADATION @ otu_OMS3_BC P 0.685  checks 2
~ #9   b2_exc_high            -> idk       FEC_DEGRADATION @ otu_OMS5_DB P 0.560  checks 1
~ #11  fec_pre_cor_high       -> idk       FEC_DEGRADATION @ otu_OMS2_AB P 0.685  checks 1
✔ #13  rx_power_drift         -> commit    RX_POWER_DRIFT @ C.FIU.line_from_B P 0.819  checks 1
✔ #15  config_mismatch        -> commit    CONFIG_MISMATCH @ C.OTU.line_from_B P 0.978  checks 0
✔ #17  ne_power_off           -> verified  NE_POWER_LOSS @ B P 0.940  checks 1
✔ #19  board_power_off        -> commit    BOARD_POWER_LOSS @ B.OTU P 0.980  checks 0
✔ #21  board_power_off        -> commit    BOARD_POWER_LOSS @ B.FIU P 0.980  checks 0
✔ #23  fan_failure            -> verified  FAN_FAILURE @ E P 0.987  checks 0

correct commits 9/12, wrong commits 0/12, truth in the 90% set 12/12
```

Marks:

| Mark | Meaning |
|---|---|
| `✔` | Correct commit (mode and location match the label) |
| `~` | No commit, but the truth is in the 90% set (honest IDK) |
| `✘` | Wrong commit (the agent must never produce these on the fixtures) |

The three soft bit-error faults (`b1_exc_high`, `b2_exc_high`, `fec_pre_cor_high`) share almost the same symptom set. The agent correctly refuses to commit and reports the 90% set. Options: `--db`, `--incidents 1,5,17`, `--warm` (use episodic memory), `--json FILE`.

## 7.3 Knowledge-base conformance

```bash
.venv/bin/python -m diag_agent kb conformance
.venv/bin/python -m diag_agent kb conformance --json /tmp/conf.json
```

For each labelled raw incident, the documented fault mode is propagated at the true location and compared, with every window closed, against what the substrate emitted. Findings are reported for a knowledge engineer; the KB is never written. A healthy install reports about `11/13 incidents conform`. The two soft findings (a missing Expected service-down under `ne_power_off`, and an unexplained OTU_DEG under attenuation) are documented open issues, not silent tailoring.

## 7.4 Fixtures

| Path | Content |
|---|---|
| `tests/diag_agent/fixtures/fiber_cut_oms3.db` | The fibre-cut demo: raw incident 42 and its suppressed twin 43 |
| `tests/diag_agent/fixtures/variants.db` | One raw/suppressed pair per simulator fault type (12 triggers) |
| `tests/diag_agent/fixtures/history.db` | 12 past incidents away from OMS3, used only to seed warm episodic memory |
| `tests/diag_agent/fixtures/episodes_warm.sqlite` | 11 verified episodes learned from `history.db` |
| `tests/diag_agent/cassettes/fiber_cut_oms3.sqlite` | Recorded LLM answers for the fibre-cut scenario |
| `tests/diag_agent/scenarios/fiber_cut_oms3.yaml` | The scenario used by the quick start and the acceptance test |

Rebuild the fixtures after changing a simulator generator or the topology:

```bash
.venv/bin/python tools/make_fixtures.py all          # fibre-cut + variants + history
.venv/bin/python tools/make_episodes.py              # history.db → episodes_warm.sqlite
```

`make_fixtures.py` calls the simulator's generators with a seeded RNG, so the result is reproducible. The agent itself never imports those generators.

## 7.5 Episodic memory

```bash
.venv/bin/python -m diag_agent episodes list
.venv/bin/python -m diag_agent episodes build --db tests/diag_agent/fixtures/history.db \
    --path data/diag_agent/episodes.sqlite
```

Each closed diagnosis with a commit can write an episode (unless you pass `--no-learn`). The verification weight is:

| Verification | Weight |
|---|---|
| `repair_confirmed` | 1.0 |
| `operator_confirmed` | 0.9 |
| `self` | 0.5 |
| `rejected` | 0.0 |

The analogy line retrieves the top-k episodes by weighted Jaccard similarity of the frame's role signature, and transfers their conclusions onto the current resources.

## 7.6 Non-physical fixtures

`tests/diag_agent/fixtures/nonphysical.db` holds seven `config_mismatch` incidents with a cause planted in the management plane (`python tools/make_fixtures.py nonphysical`). The scorer reads the planted chain from `mgmt_labels` and reports a commit as correct only if the root cause matches; a correct manifestation or mechanism with "cause not determined" counts as partial (`~`).

```bash
.venv/bin/python -m diag_agent score --no-llm --db tests/diag_agent/fixtures/nonphysical.db
.venv/bin/python -m pytest tests/diag_agent/test_nonphysical.py -q
```

See [guide 10](10-gui-and-non-physical-faults.md). After changing a prompt or the first-pass knowledge, re-record the fibre-cut LLM cassette, or `test_a4` fails with a cassette miss. Then update `llm.cache.recorded` in the scenario file (guide 4 §4.3). Changing only `.env` or `max_tokens` needs no re-recording:

```bash
.venv/bin/python -m diag_agent replay --scenario tests/diag_agent/scenarios/fiber_cut_oms3.yaml --cache-mode read_write --no-learn --store /tmp/c.sqlite
```
