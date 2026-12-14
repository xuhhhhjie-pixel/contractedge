# Retiring a closed candidate build failure

An operator can use `technical_stop_continuation.py --scored-build` with
`--original-root`, `--original-round-sha256`, `--original-unit`,
`--stopped-slot` and a fresh `--out` selection. This option is limited to
ordinary serial BASELINE with resource admission waits. It requires an
authorized frozen parent, a sealed and reproducible patch, fully settled
charges, exactly one independent invocation, a bound candidate BUILD_FAIL,
a terminal stop at that score and confirmed worker exit. A transport error,
unknown outcome, unscored candidate, unrecognized reason, missing evidence
or partial launch requires separate investigation.

The original round remains stopped. Count all of the failed arm's costs,
its raw build failure and one score in the planned denominator. Its
behavior remains UNKNOWN. No arm can be regenerated or rescored here.

The new selection is a proposal for the exact never-started suffix. Normal
preparation and authorization apply separately. Verification rechecks the
source evidence, order, seeds, methods, scoring inputs, wire bytes, resources,
limits and fresh identities. The existing one-shot claim is shared with
other technical continuation policies. Strict rounds retain their original
stop behavior. No release evidence, private path or operator authority is
provided by this change.
