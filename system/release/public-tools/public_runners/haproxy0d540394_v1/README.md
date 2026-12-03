# HAProxy public raw runner proposal

This runner compiles the actual edited whole source using its original Makefile and runs HAProxy against the selected public native ConfigMaps. It records CLI replies, HTTP responses, process logs, complete candidate source and binary hashes, bounded Docker logs, and exact owned container cleanup. It performs no semantic grading and loads no oracle, Fixed source, repair diff, or private case material.

Prepare an editable workspace with `workspace.json` containing `case_id: RW-HAPROXY-0D540394`, `source_sha256: 9653e4e0bab83f57e46c33bb711b66f86fcb0fc4b6fd915d4ad28f4b3ac22142`, `source_root`, and `inputs_root`. Roots may be workspace-relative paths or absolute contained paths. The source root is the complete official Broken project; production C/header edits are allowed. The input root contains the four byte-pinned files in `public-inputs/`. These public files contain no repair or hidden grader. Git metadata is excluded from the build snapshot.

Run:

```sh
python3 run_haproxy_public.py --workspace /path/to/prepared-workspace --output /path/to/new-output --fixture both --lock-root /path/to/shared-primary-lock-directory
```

The optional lock root contains `runtime-calibration-slot.lock`; omitting it uses a per-output lock. A public caller may select `trigger`, `control`, or `both`. Existing coordination should pass the shared primary lock. The runner requires rootless Docker, existing pinned builder/runtime images, two CPUs, 6 GB, at least 24 GiB free disk and 20 GiB available RAM. Docker networking is disabled; HTTP uses only container loopback.

`EXECUTION_PASS` means the native build and raw observer ran and produced observations. A Broken trigger returning HTTP 503 is still a successful raw execution. Read `trigger-raw.json` and `control-raw.json` to inspect behavior. All semantic judgments belong to the separate private grader.

The public observer is byte-identical to the qualified native raw observer (`d25f78bf1b496334ec3c45d8c05468e54f277568300c119b3226b43e3fce774a`). Ordinary runner execution always builds the edited source; there is no prebuilt-binary execution option.
