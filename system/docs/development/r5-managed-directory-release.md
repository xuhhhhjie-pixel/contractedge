# R5 administrator-side runtime verification

The release operator can package `r5_managed_release.py`, `r5_runtime.py`,
`file_result_handoff.py` and `haproxy_directory_attachment.py` into
an immutable, case-specific evaluation directory. The registry must bind the
runner, all its imports, the assets, a sibling `NATIVE.json` and the
`native_release_score.py` route independently. The release entry validates
the declared case, Broken archive and raw adapter before calling the bound
delegate once. Deployment files and private receipts stay in the evaluation
account. The generation controller never loads them.

The file protocol supports the Alloy and Istio native result layouts. In
these protocols a valid semantic failure can have a successful driver
exit. The evaluator exit for this outcome is 1. The Istio candidate can
also exit 1 if the observation confirms the failure. An invalid patch never
acquires a behavioral verdict. The receipt links the candidate patch,
observation, run identity, cache, adapter, source and each closed runtime.

The direct directory route checks four HAProxy phases. The two wrapped
routes keep their original classifier, adapter and proxy identities. Only
the directory in their path binding is relocated. An original execution
failure reported as `RUN_FAIL` at the outer boundary is recorded as
`EXECUTION_FAIL` in the common contract, with the original label preserved.
A shared storage object may back two identical archive entries, with a
separate read-only file in each required location. Each invocation gets
a fresh execution directory and a fresh lock.

The Docker proxy verifies the isolation flags, working directory, mounts and
images for each phase. It writes the ownership marker before launch. On
interruption the paired cleanup entry reconciles the exact name, complete
container ID, image, scope labels and, for HAProxy, the native token. Absence
requires a positive Docker response. Unavailable Docker, stale IDs, partial
ownership or runtime mismatches fail closed. Forced cleanup cannot establish
a successful native behavioral outcome.

The Dapr deployment uses the separate Dapr entry and receipt contract. No
case registration, model allowance, authority, private evaluator or reference
is supplied by this tooling. Adopt an exact deployment only after real
closure probes, case-attributed resource measurement, delivery and permission
checks, administrative binding and no-transport qualification.
