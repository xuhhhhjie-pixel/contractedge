# Frozen resource admission waiting

An ordered release selects `resource-admission-wait-v1` explicitly in its
selection and round index. Unit locks bind the selection and gate implementation.
Unselected rounds retain their existing direct admission checks. Generation
profiles, method tools, scorer assets and scoring classifications are shared with
the previous release.

The gate observes rootless Docker, host and Docker-ancestor memory pressure,
memory limits and events, free RAM and swap, and the frozen disk, inode and
backing-store floors. A temporary shortfall produces an immutable UTC record
with the unit or score identity, stage, observed values, threshold and cumulative
wait. After a refusal, the gate requires three healthy observations at
30-second intervals. After 30 minutes it records `PAUSED_FOR_RESOURCE` and stops
at that boundary. Observations are separate from generation and scoring work
and do not reset their clocks. A journal can be reopened for the same identity
to recheck resources. Existing Live, unit and score claims still apply. A
claimed or indeterminate execution requires inspection of those claims before
resuming. A scorer that started cannot be invoked again by the gate.

The first-score recovery route handles an archived, successfully sealed Live
that stopped at the identified pre-score memory gate, with proof of zero
scoring calls. It verifies original dispatch accounting, process closure,
replay, patch, scorer binding and one-shot registry before any new claim. The
separate continuation policy requires the actual legally closed first-score
receipt and admits only the original never-started suffix. Historically stopped
slots and original attempts retain their recorded status.
