#!/usr/bin/env bash
# Stream-archive server directories (relative to a server base dir) to a local
# directory as zstd tarballs, verifying the stream SHA-256 on both sides.
# Nothing is deleted here. Usage: archive_dirs.sh LOCAL_DIR SERVER_BASE NAME...
set -u
dest=$1; base=$2; shift 2
mkdir -p "$dest"
ssh -o BatchMode=yes lab-server "mkdir -p ~/archive-receipts"
for name in "$@"; do
  out="$dest/$name.tar.zst"
  if [ -e "$out.ok" ]; then echo "$name SKIP already verified"; continue; fi
  ssh -o BatchMode=yes lab-server "cd $base && find $name -xdev -printf '%y %s %T@ %p\n' 2>/dev/null > ~/archive-receipts/$name.files.txt; tar -C $base -cf - $name 2> ~/archive-receipts/$name.tar.err | zstd -q -T16 -6 | tee >(sha256sum | cut -d' ' -f1 > ~/archive-receipts/$name.tar.zst.sha256)" > "$out"
  rc=$?
  sleep 2
  remote=$(ssh -o BatchMode=yes lab-server "cat ~/archive-receipts/$name.tar.zst.sha256")
  local_sum=$(sha256sum "$out" | cut -d' ' -f1)
  scp -q "lab-server:archive-receipts/$name.files.txt" "lab-server:archive-receipts/$name.tar.err" "$dest/" 2>/dev/null
  if [ $rc -eq 0 ] && [ -n "$remote" ] && [ "$remote" = "$local_sum" ] && zstd -q -t "$out"; then
    echo "$local_sum" > "$out.ok"
    echo "$name OK $(du -h "$out" | cut -f1) sha=$local_sum unreadable=$(grep -c 'Cannot open\|Permission denied' "$dest/$name.tar.err")"
  else
    echo "$name FAIL rc=$rc remote=$remote local=$local_sum"
  fi
done
