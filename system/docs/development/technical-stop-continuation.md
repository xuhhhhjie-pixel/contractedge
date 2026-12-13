# Technical stop continuation

The existing serial policy remains strict by default. A new selection may opt
into technical-stop-continuation-v1 following a closed BASELINE score with
one consumed invocation, corroborated rootless Docker service termination by
systemd-oomd, a raw infrastructure failure with zero behavior cells, and a
confirmed daemon restart. This first contract rejects every other failure
state. No generator or scorer is invoked for the original arm.

The real stopped receipt, unit lock, complete prior units, sealed tree,
physical replay, settlement, score approval and single-use records are
validated. Journal details are read back at their local cursors. A new round
binds the stop receipt and the original frozen suffix. A partial first unit
keeps its original unit number and seed in the selection. Later units use the
normal real predecessor checks. A cross-round exclusive claim prevents
using the same stopped round twice. After an interruption, inspect the
claim, live unit and score state. A claimed unit is not launched again.

Prepare the new selection with technical_stop_continuation.py and the
ordinary prepare_round.py and explicit authorization. The execution lock
also binds the selection, stop receipt, technical_stop_continuation.py and
host_admission.py. Retain exact raw outputs privately. A separate later
round still requires a recognized real predecessor and its own
authorization. technical_continuation_export.py combines read-only exports
using the original planned case list and rejects duplicate started cases.
Preserve raw technical failures and unknown behavior.

For the opted-in suffix, the supervisor acquires the user's
/run/user/<uid>/contractedge-heavy-work.lock for each unit. Queue other
heavy project workloads behind this lock. Keep expensive tests and
calibrations unscheduled while the suffix is active. Before generation and
scoring, require Docker to respond, measure host and Docker ancestor memory
pressure, and reserve the larger of the scoring memory registration and
method memory plus an 8 GiB public-execution allowance. Reserve an additional
4 GiB, or 8 GiB if less than 10% of swap is free. The host/cgroup pressure
limit is 10% some and 2% full over 10 seconds, or 5%/1% with low swap.
These launch thresholds are not measured workload peaks. Existing disk,
inode, runtime and paid-request limits continue to apply.

A later BASELINE batch may explicitly bind a technical completion reference
inside the ordinary predecessor entry. It identifies the child round and its
full digest with the same versioned policy. The verifier reads the child's
exclusive claim and requires all of its real unit receipts to close. A
missing or stopped child blocks the next batch. This can be used with the
existing first-score recovery only when its original full batch identity and
closure are also verified.
