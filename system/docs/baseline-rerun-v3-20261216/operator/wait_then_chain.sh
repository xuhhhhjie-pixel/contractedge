#!/bin/sh
# Start the next chain only after the running chain has exited.
cd /home/zyw/ce-rerun-v3-20261216 || exit 1
while pgrep -f "^/bin/sh ./run_chain.sh" > /dev/null; do sleep 60; done
[ -e STOP ] && exit 0
tail -1 rounds-run/chain.log | grep -q "ALL ROUNDS DONE" || { echo "$(date -u +%FT%TZ) previous chain did not finish cleanly; follow-up chain not started" >> rounds-run/chain.log; exit 3; }
echo "$(date -u +%FT%TZ) follow-up chain: rounds $ROUNDS" >> rounds-run/chain.log
exec ./run_chain.sh
