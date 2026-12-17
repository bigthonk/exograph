# Audit P0 check 0.12 run B (12b): fault-injection driver, commit 82c8c3f. Scratch tooling kept so the
# matrix in 12b-fault-matrix.tsv can be rerun. Run from a scratch directory holding copies of every
# 12b-driver-* file, with B=<exograph binary> and W=<that directory> exported:
#   bash 12b-driver-template.sh && bash 12b-driver-append.sh && bash 12b-driver-sync.sh
#   bash 12b-driver-hosted.sh; GAP=0 bash 12b-driver-abandon.sh
# Results go to $W/results.tsv and $W/results_sync.tsv. chmod is used only under $W/cases.
. ./12b-driver-lib.sh
hcase() { # hcase name fault restore
  fresh "$1"; printf '\n[hosted]\ncommit_seconds = 1\n' >> $R/exograph.toml
  local tok; tok=$("$B" credential issue --root $R --as agent:bot --for person:alex 2>/dev/null | python3 -I -c 'import json,sys;print(json.load(sys.stdin)["token"])')
  "$B" serve --root $R --http 127.0.0.1:0 > $C/out 2> $C/err & local pid=$!
  for i in $(seq 1 50); do grep -q 'committed' $C/err && break; sleep 0.2; done
  local port; port=$(grep -o '127.0.0.1:[0-9]*' $C/err | head -1)
  local G=$R/vaults/person/alex/.git V=$R/vaults/person/alex
  local c0; c0=$(cd $V && git rev-list --count HEAD 2>/dev/null)
  eval "$2"
  local ck; ck=$(cks $V/projects/p.md)
  local ans; ans=$(python3 -I 12b-driver-http.py http://$port/mcp "$tok" note_append "{\"note\":\"projects/p.md\",\"expected_checksum\":\"$ck\",\"observations\":[$(obs hosttok)]}" | cut -c1-120)
  sleep 4
  local errs1; errs1=$(tail -n +3 $C/err | sort | uniq -c | tr '\n' ' ' | cut -c1-300)
  local c1; c1=$(cd $V && git rev-list --count HEAD 2>/dev/null)
  eval "$3"
  sleep 4
  local c2; c2=$(cd $V && git rev-list --count HEAD 2>/dev/null)
  local dirty; dirty=$(cd $V && git status --porcelain 2>&1 | tr '\n' ' ' | cut -c1-150)
  local lock; lock=$(ls $G/index.lock 2>/dev/null)
  kill $pid; wait $pid 2>/dev/null
  printf '%s\tanswer=%s\tcommits before=%s under-fault=%s after-restore=%s\tdirty-after=%s\tindex.lock-after=%s\tstderr=%s\n' "$1" "$ans" "$c0" "$c1" "$c2" "$dirty" "$lock" "$errs1"
}
hcase hosted/none ':' ':'
hcase hosted/git-ro 'chmod -R a-w $G' 'chmod -R u+w $G'
hcase hosted/git-objects-ro 'chmod -R a-w $G/objects' 'chmod -R u+w $G/objects'
hcase hosted/git-HEAD-empty 'cp $G/HEAD $C/HEAD.bak; : > $G/HEAD' 'cp $C/HEAD.bak $G/HEAD'
hcase hosted/git-indexlock 'touch $G/index.lock' 'rm -f $G/index.lock'
hcase hosted/git-config-garbage 'cp $G/config $C/config.bak; printf "[[[\n" > $G/config' 'cp $C/config.bak $G/config'
hcase hosted/git-refs-ro 'chmod -R a-w $G/refs' 'chmod -R u+w $G/refs'
hcase hosted/git-missing 'mv $G $C/git.aside' 'mv $C/git.aside $G'
