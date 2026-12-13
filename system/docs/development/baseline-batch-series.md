# Ordered BASELINE batch series

A BASELINE selection may bind `baseline_series` with three fields:

- `plan_sha256` identifies the preregistered aggregate roster and order.
- `batch` is the 1-based batch position, from 1 to 3.
- `predecessors` lists each earlier round in order, with its absolute canonical
  `root` and immutable `round_sha256`. This list is empty for batch 1.

Prepare each 50-case round from the same reviewed implementation and dataset and
bind the earlier prepared round digests into the next selection. Every round
retains its own authorization and budget. A missing earlier claim may appear as
`WAITING_FOR_REAL_BATCH_PREDECESSOR` during no-transport preparation.

Before a paid launch, the existing round guard checks predecessor digests,
common contract and disjoint case/run identities. All preceding logical units
must have real claims and matching completion, score, replay, and accounting
receipts. Their supervisors must have recorded normal completion. Interrupted,
unscored or isolated predecessor units do not unlock a subsequent round.
The next round also performs its normal same-device resource preflight.
Completed evidence remains at its original paths under this policy.

This option does not add a provider invocation, change request appearance,
or grant execution approval. The existing single-round format remains
supported. Aggregate registration and any later paid approvals must identify
the exact roster, selection and all round digests.
