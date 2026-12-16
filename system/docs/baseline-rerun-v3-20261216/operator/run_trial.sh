#!/bin/sh
# Baseline rerun standard v3: two-case mechanism trial (no hidden scoring).
# Serial: prepare -> preflight -> draft -> authorize -> execute, one case at a time.
set -u
W=/home/zyw/entry-check-20261210/work
R=/home/zyw/ce-rerun-v3-20261216
S=$R/repo/system
P=$W/venv/bin/python
export DOCKER_HOST=unix:///run/user/1009/docker.sock PYTHONPATH=$S/src PYTHONDONTWRITEBYTECODE=1 MSWEA_SILENT_STARTUP=1
SOURCE='User instruction in the Claude Code session on 2026-12-16 (Shanghai): run a two-case test of the baseline rerun standard v3 before the smoke test'
cd "$R/repo" || exit 1
umask 077
N=0
for C in RW-HELM-CONTROLLER-1411 R4-KEDA-8033; do
  N=$((N+1))
  B=$R/batches/trial-$C
  free_gb=$(df -BG --output=avail / | tail -1 | tr -dc 0-9)
  echo "$(date '+%F %T') $C start free=${free_gb}G"
  if [ "$free_gb" -lt 20 ]; then echo "$C STOP low disk"; exit 1; fi
  "$P" system/release/live.py prepare --root "$W" --batch "$B" --admin "$W/admin" --seed 1 --mode single \
      --standard baseline-rerun-v3-20261216 --case "$C" > "$R/logs/trial-$C.prepare.log" 2>&1 || { echo "$C prepare failed"; exit 1; }
  FREEZE=$(sha256sum "$B/freeze.json" | cut -d' ' -f1)
  SLOT="$C.BASELINE"
  "$P" system/release/live.py preflight --batch "$B" --freeze "$FREEZE" --slot "$SLOT" \
      > "$R/logs/trial-$C.preflight.log" 2>&1 || { echo "$C preflight failed"; exit 1; }
  # History: opening ledger plus every earlier trial ledger in this root.
  "$P" - "$R" "$N" <<'EOF'
import hashlib, json, sys
from pathlib import Path
root, n = Path(sys.argv[1]), int(sys.argv[2])
history = json.loads((root/'history-01.json').read_text())
for ledger in sorted(root.glob('batches/trial-*/live-*/money.json')):
    history['separate_prior_ledgers'][str(ledger)] = hashlib.sha256(ledger.read_bytes()).hexdigest()
(root/f'history-trial-{n:02d}.json').write_text(json.dumps(history, indent=2) + '\n')
EOF
  H=$R/history-trial-$(printf %02d $N).json
  "$P" system/release/live.py draft --batch "$B" --freeze "$FREEZE" --slot "$SLOT" --provider "$R/provider.json" \
      --history "$H" --out "$R/auth-trial-$C.draft.json" > "$R/logs/trial-$C.draft.log" 2>&1 || { echo "$C draft failed"; exit 1; }
  "$P" - "$R/auth-trial-$C.draft.json" "$R/auth-trial-$C.json" "$SOURCE" <<'EOF'
import json, sys
record = json.load(open(sys.argv[1]))
record['status'] = 'AUTHORIZED'
record['source'] = sys.argv[3]
open(sys.argv[2], 'x').write(json.dumps(record, indent=2, sort_keys=True) + '\n')
EOF
  "$P" system/release/live.py execute --batch "$B" --freeze "$FREEZE" --slot "$SLOT" --provider "$R/provider.json" \
      --history "$H" --authorized "$R/auth-trial-$C.json" > "$R/logs/trial-$C.execute.log" 2>&1
  echo "$(date '+%F %T') $C execute=$?"
done
echo "$(date '+%F %T') TRIAL_DONE"
