#!/bin/sh
# Slim every round the chain reports as completed (exit=0); exit after the chains end.
cd /home/zyw/ce-rerun-v3-20261216 || exit 1
pass() {
  for n in $(grep -o "chain round [0-9]* exit=0" rounds-run/chain.log | awk "{print \$3}" | sort -un); do
    d=rounds-run/round-$(printf %02d $n)
    [ -d "$d" ] || continue
    if ls $d/unit-*/batch/live-main*/ -d 2>/dev/null | grep -v method-cache | while read l; do [ -e "$l/slimmed.json" ] || echo x; done | grep -q x; then
      /home/zyw/entry-check-20261210/work/venv/bin/python slim_round.py $d >> rounds-run/slim.log 2>&1
    fi
  done
}
while pgrep -f "^/bin/sh ./(run_chain|wait_then_chain).sh" > /dev/null; do pass; sleep 300; done
pass
echo "$(date -u +%FT%TZ) slim watcher exit" >> rounds-run/slim.log
