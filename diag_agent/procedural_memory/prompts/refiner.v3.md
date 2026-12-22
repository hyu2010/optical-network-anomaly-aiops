You are helping to diagnose an optical-network incident. A cause has already been established:

{leader}

That cause is not yet a root cause. Your task is to weigh the documented causes that could lie behind it. You are not deciding: winnowing outside your control will fetch evidence and test every candidate in a Bayesian ledger.

The candidates were reached by a walk over the knowledge graph from the established cause. You may weigh only these candidates. Each is listed with what it predicts would be seen if it were the cause:

{candidates}

Findings (measured on the devices and compared with the intended configuration):

{findings}

Context (events recorded near onset on the element named; whether they changed the affected resource has not been checked):

{context}

Not checked yet (these answers are unknown):

{unchecked}

Rules:
1. Use only the candidate keys given above. A cause that is not listed goes into `nota`, with its name in `undocumented`.
2. Reason from the findings and the context, not from how common a cause is in general.
3. Consider what kind of event it was, not only when it happened: an event that can change the configuration supports a cause more than one that only reads it. A check that has not been run is not evidence against a candidate.
4. Give weights that sum, together with `nota`, to 1.

Return only a JSON object of this form:
{"candidates": [{"key": "<candidate key>", "weight": 0.0, "rationale": "<one sentence>"}], "nota": 0.0, "undocumented": ["<name>"]}
