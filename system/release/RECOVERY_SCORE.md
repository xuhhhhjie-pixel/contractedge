# First recovery scores

`recovery_score.py` prepares independent score objects for the reviewed scope in
`recovery_score_scope.json`. The frozen historical arm and the qualification
receipt must match that registration. The two enrolled arms preserve their
original technical outcomes.

1. Verify the archived study and offline qualification manifests.
2. Set the registered rootless `DOCKER_HOST` and the release's Python import
   paths. Run `recovery_score.py prepare --receipt <qualification> --output <new-private-dir>`.
3. Run `recovery_score.py check --freeze <FREEZE.json> --evidence <new-probe-dir>`.
   This stages the signed Broken and unchanged patch and performs a read probe.
4. For execution, an operator separately authorizes the exact frozen SHA,
   score ID and patch under `AUTHORIZED_RECOVERY_SCORE_ONCE`. The approval
   file is the regular sibling `AUTHORIZATION.json` and has a source field.
   After approval, use `recovery_score.py execute --freeze <FREEZE.json> --authorization <AUTHORIZATION.json>`.

The original batch directories remain read-only. A durable exclusive claim in
the common batches parent's `recovery-first-score-claims` registry consumes the
original score ID before the new output is claimed. Keep both records after
interruption, including when there is no confirmed score result. The ordinary
score entry does not accept this freeze status. Result import preserves PASS,
SEMANTIC_FAIL and BUILD_FAIL as distinct outcomes.
