# Working notes for agents

Run everything from the repository root with the project venv.

| Task | Command |
|---|---|
| Tests | `.venv/bin/python -m pytest -q` (about 90 s) |
| Live LLM tests (opt-in, cost tokens) | `DIAG_LIVE_LLM=1 .venv/bin/python -m pytest -q -m live` (about 2 min, about 18 calls; skipped without the variable) |
| Rebuild semantic memory | `.venv/bin/python -m diag_agent kb build --force` — needed after any change under `diag_agent/semantic_memory/`, to a method script in `diag_agent/procedural_memory/grounding/methods/`, or to `data/yang/*.json` |
| Fibre-cut demo | `.venv/bin/python -m diag_agent replay --scenario tests/diag_agent/scenarios/fiber_cut_oms3.yaml --no-learn` |
| Non-physical demo | `.venv/bin/python -m diag_agent replay --scenario tests/diag_agent/scenarios/stale_restore_b.yaml --no-learn` |
| Score fixtures | `.venv/bin/python -m diag_agent score --no-llm [--db tests/diag_agent/fixtures/nonphysical.db]` |
| GUI | `.venv/bin/python -m diag_agent serve` then `http://127.0.0.1:8040/ui/` |
| Regenerate fixtures | `.venv/bin/python tools/make_fixtures.py {fibre-cut,variants,history,nonphysical}`; intent: `tools/make_intent.py` |

Things to know:

- `replay` without `--no-learn` writes to `data/diag_agent/episodes.sqlite` and `incidents.sqlite` (git-ignored runtime stores). Use `--no-learn --store /tmp/x.sqlite` for experiments.
- The LLM cassette `tests/diag_agent/cassettes/fiber_cut_oms3.sqlite` is keyed on the full prompt. Changing `prompts/proposer.v1.md` or anything the first-pass tools return invalidates it; re-record with `--cache-mode read_write` (needs the key in `.env`) and update `llm.cache.recorded` in the scenario file.
- Refinement-only fault modes (`dx:refinementOnly true`) are excluded from `sem.modes()`; use `sem.mode(id)` / `sem.all_modes()`.
- In method YAML, do not use the key `on` (YAML reads it as a boolean); branches are under `branches`.
- Design docs: `docs/design/` (08 non-physical test case, 09 knowledge graph and Option C, 10 GUI).
