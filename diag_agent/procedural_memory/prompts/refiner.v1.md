You are helping to diagnose an optical-network incident. A cause has already been established:

{leader}

That cause is not yet a root cause. Your task is to weigh the documented causes that could lie behind it. You are not deciding: winnowing outside your control will fetch evidence and test every candidate in a Bayesian ledger.

The candidates were reached by a walk over the knowledge graph from the established cause. You may weigh only these candidates. Each is listed with what it predicts would be seen if it were the cause:

{candidates}

Evidence held so far (device readings compared with the intended configuration, and occurrences near onset):

{evidence}

Rules:
1. Use only the candidate keys given above. A cause that is not listed goes into `nota`, with its name in `undocumented`.
2. Reason from the evidence held, not from how common a cause is in general.
3. Give weights that sum, together with `nota`, to 1.

Return only a JSON object of this form:
{"candidates": [{"key": "<candidate key>", "weight": 0.0, "rationale": "<one sentence>"}], "nota": 0.0, "undocumented": ["<name>"]}
