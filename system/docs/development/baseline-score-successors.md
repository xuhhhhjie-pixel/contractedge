# Append-only score registration across BASELINE rounds

A later ordered BASELINE selection can set
`baseline_series.score_successor` to `append-only-score-registrations-v1`.
Keep the predecessor references and their original round digests. Keep the
prior case order, dataset, implementation, limits and delivery policy.
The later round and its provider approval still bind the actual new commit.

Historical commit objects must be locally available. Use a clone with
sufficient history to verify the predecessor commit as an ancestor. The
proof inspects the actual Git tree diff and the old and new locked
registries. Existing case registrations must have identical values and every
added case must belong to the pinned roster. Arbitrary runtime, renderer,
provider, scoring consumer and authorization code changes are rejected.
Release metadata, the scoped compatible bridge and its tests can differ.

Normal per-unit runtime checks still require real claims, closure, delivery
and score receipts with their original identities. An unfinished or
technically stopped predecessor cannot be replaced with a synthetic receipt.
New scoring tools can be supplied as digest-bound assets for a new case.
Any shared execution change outside this narrow policy requires its own
review and version transition.

The approved permission-probe-only Helm shell transition is verified by exact
old and new source SHA-256. The independent scorer and ordinary generation
are unaffected. Other probe changes still fail the protected path check.

## Explicitly reviewed scoring and resource changes

New BASELINE selections can opt into `reviewed-score-transitions-v1` through
`baseline_series.score_successor`. The existing append-only policy keeps its
original checks. A later selection can upgrade from the append-only policy.
After opting in, later batches must retain the reviewed policy.

The verifier walks the first-parent release history from the actual predecessor
commit returned by its closure gate. It checks published registrations at every
edge. Ordinary edges still apply the existing protected-path check. A reviewed
edge requires the exact parent, merge commit, merge tree and complete set of
protected paths from the checked-in review. A protected change to generation
code stays outside the scoring review surface. A review for another commit or
an equivalent side-branch tree provides no exception.

The initial reviews cover the ordinary merges of PR #93 and #94. The published
case roster, prompt and live controller, generation implementation, model
budget, public tools, dependency lock, existing score locks, scoring binder's
legacy branches and permission probes were checked for compatibility. Pulumi
time and closure opt in only through that case's explicit registered route.
AWS introduces tools that no existing case uses. No new score registrations
or cross-batch closure records are supplied by this software change.

For future changes, review the whole effective release diff, test the scope
including refusals, pin the exact merge edge and confirm unchanged generation
and existing score contracts. The successor list in a round is never a place
to authorize unreviewed code. Resource or scoring qualifications and the actual
predecessor completion remain independent requirements.

The opt-in path protects both the verifier and the round guard on every later
edge. Its bootstrap is restricted to the reviewed maintenance parent, the
exact round-guard digest, and the verifier actually executing the check. The
existing append-only policy retains its historical behavior.
