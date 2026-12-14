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

## Keep delegate fixtures inside the administrator boundary

For an R5 deployment, build the complete relative path and SHA-256 map from
the private, validated inventory. Use `r5_private_index.published(evaluation,
case, full_map)` to obtain the registry's evaluation map. It locks the route,
Broken source, native adapter, runner and its imports, and the digest of
the runner's sibling `NATIVE.json`. The latter pins every transitive file.
The checked file inventory stays private because a delegate can include
historical calibration fixtures. No individual fixture index is distributed
with the generation environment.

Run `bind_score_assets.py` into a fresh private staging directory. Use
`r5_private_index.expand(evaluation, case, registry_map)` to verify the
private inventory before freezing. Check it equals the independently
validated full map. Require the original staged files to match all direct
evaluation and tool entries. Add every expanded absolute file and digest
to a **new** private admin record, preserving all other fields. Bind that
record with `live.score_binding` and run the usual permission and no-transport
checks. Retain the staged and final records separately. Any missing, extra
or changed member of the declared inventory, symlink, noncanonical path
or case mismatch invalidates this preparation. The runtime also rechecks
the route, native manifest and declared files before scoring.
