#!/bin/sh
# Run the independent rerun rounds in order; stop at the first round that does not complete.
cd /home/zyw/ce-rerun-v3-20261216 || exit 1
for n in ${ROUNDS:-9 2 3 4 5 6 7 8}; do
  echo "$(date -u +%FT%TZ) chain round $n begin" >> rounds-run/chain.log
  /home/zyw/entry-check-20261210/work/venv/bin/python rerun_driver.py $n >> rounds-run/driver-round-$(printf %02d $n).log 2>&1 < /dev/null
  rc=$?
  echo "$(date -u +%FT%TZ) chain round $n exit=$rc" >> rounds-run/chain.log
  [ $rc -eq 0 ] || exit $rc
done
echo "$(date -u +%FT%TZ) chain ALL ROUNDS DONE" >> rounds-run/chain.log
