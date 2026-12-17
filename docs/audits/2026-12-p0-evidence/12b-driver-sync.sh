# Audit P0 check 0.12 run B (12b): fault-injection driver, commit 82c8c3f. Scratch tooling kept so the
# matrix in 12b-fault-matrix.tsv can be rerun. Run from a scratch directory holding copies of every
# 12b-driver-* file, with B=<exograph binary> and W=<that directory> exported:
#   bash 12b-driver-template.sh && bash 12b-driver-append.sh && bash 12b-driver-sync.sh
#   bash 12b-driver-hosted.sh; GAP=0 bash 12b-driver-abandon.sh
# Results go to $W/results.tsv and $W/results_sync.tsv. chmod is used only under $W/cases.
. ./12b-driver-run.sh
OUT2="$W/results_sync.tsv"; : > "$OUT2"
ssumm() { python3 -I -c '
import json,sys
t=sys.stdin.read()
try:
  d=json.loads(t[t.index("{"):])
  if "error" in d: print("error "+d["error"]["code"]+": "+d["error"]["message"][:200].replace("\n"," ")); sys.exit()
  errs=[r.get("repo","")+": "+str(r.get("error"))[:200] for r in d.get("repos",[]) if r.get("error")]
  print("ok="+str(d.get("ok"))+" vault="+json.dumps(d.get("vault"))+(" repo-errors: "+"; ".join(errs) if errs else "")+(" keys="+",".join(k for k in d if k not in ("ok","repos","vault")) if set(d)-{"ok","repos","vault"} else ""))
except Exception: print("raw: "+t.strip().replace("\t"," ").replace("\n"," | ")[:250])
'; }
found() { call search "{\"query\":\"$1\"}" 2>/dev/null | grep -c '"loc"'; }
scase() {
  local name="$1" op="$2" fault="$3" restore="$4"
  fresh "$name"
  # pending changes: a new commit in the source repo and an owner-edited note
  printf 'pub fn codetok%s() -> u32 { 2 }\n' 1 >> "$S/lib.rs"; (cd "$S" && git commit -qam two)
  printf -- '- [fact] notetok1 by hand (2026-12-11)\n' >> "$R/$P/projects/p.md"
  eval "$PRE2" 2>/dev/null
  local before; before=$(manifest "$R")
  eval "$fault"
  local outp ex; outp=$(eval "$op" 2>"$C/stderr"); ex=$?
  local ans; ans=$(echo "$outp" | ssumm); [ -z "$outp" ] && ans="no stdout"
  local fc fn; fc=$(found codetok1); fn=$(found notetok1)
  eval "$restore"
  local after; after=$(manifest "$R")
  local s2; s2=$("$B" sync --root "$R" 2>&1 | ssumm)
  local fc2 fn2; fc2=$(found codetok1); fn2=$(found notetok1)
  local st; st=$(call status '{}' 2>&1 | python3 -I -c 'import json,sys; d=json.load(sys.stdin); print(json.dumps(d.get("vault")), json.dumps(d.get("totals")), "role="+d["server"]["role"])' 2>&1 | head -c 200)
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$name" "$ans" "$ex" "code=$fc note=$fn" "$(diffm "$before" "$after")" "$(diffidx "$before" "$after")" "$s2" "code=$fc2 note=$fn2" "$st" "$(head -c 300 "$C/stderr" | tr '\n\t' '  ')" "$(ls "$R/index" 2>/dev/null | tr '\n' ' ')" "" >> "$OUT2"
}
SY='"$B" sync --root "$R"'
SN='"$B" sync --root "$R" --no-fetch'
PRE2='CAT=$R/index/catalog-v1.sqlite; SH=$R/index/shards/example.test/acme/src-v1.sqlite; MIR=$R/mirrors/example.test/acme/src.git'
scase "sync/none" "$SY" ':' ':'
scase "sync-nofetch/none" "$SN" ':' ':'
scase "sync/mirror-ro" "$SY" 'chmod -R a-w $MIR' 'chmod -R u+w $MIR'
scase "sync/mirror-objects-ro" "$SY" 'chmod -R a-w $MIR/objects' 'chmod -R u+w $MIR/objects'
scase "sync/mirror-refs-ro" "$SY" 'chmod a-w $MIR/packed-refs $MIR/refs/heads $MIR; ' 'chmod u+w $MIR/packed-refs $MIR/refs/heads $MIR'
scase "sync/mirror-half-deleted" "$SY" 'rm -rf $MIR/objects/pack $MIR/objects/??' ':'
scase "sync/mirror-HEAD-empty" "$SY" ': > $MIR/HEAD' ':'
scase "sync/mirror-config-garbage" "$SY" 'printf '"'"'[[[\n'"'"' > $MIR/config' ':'
scase "sync/mirror-is-file" "$SY" 'rm -rf $MIR; echo x > $MIR' 'rm -f $MIR'
scase "sync/index-dir-ro" "$SY" 'chmod 555 $R/index' 'chmod 755 $R/index'
scase "sync/shards-dir-ro" "$SY" 'chmod -R a-w $R/index/shards' 'chmod -R u+w $R/index/shards'
scase "sync/catalog-ro" "$SY" 'chmod 444 $CAT' 'chmod 644 $CAT'
scase "sync/catalog-zero" "$SY" ': > $CAT' ':'
scase "sync/catalog-halved" "$SY" 'truncate -s 61440 $CAT' ':'
scase "sync/catalog-garbage" "$SY" 'head -c 122880 /dev/urandom > $CAT' ':'
scase "sync/shard-ro" "$SY" 'chmod 444 $SH' 'chmod 644 $SH'
scase "sync/shard-zero" "$SY" ': > $SH; rm -f $SH-wal $SH-shm' ':'
scase "sync/shard-halved" "$SY" 'truncate -s 98304 $SH; rm -f $SH-wal $SH-shm' ':'
scase "sync/shard-garbage" "$SY" 'head -c 196608 /dev/urandom > $SH; rm -f $SH-wal $SH-shm' ':'
scase "sync/leaselock-ro" "$SY" 'chmod 444 $R/index/lease.lock' 'chmod 644 $R/index/lease.lock'
scase "sync/config-unreadable" "$SY" 'chmod 000 $R/exograph.toml' 'chmod 644 $R/exograph.toml'
scase "sync/vault-note-unreadable" "$SN" 'chmod 000 $R/$P/projects/p.md' 'chmod 644 $R/$P/projects/p.md'
scase "sync/vault-dir-unreadable" "$SN" 'chmod 000 $R/$P/projects' 'chmod 755 $R/$P/projects'
scase "sync/writes-unreadable" "$SN" 'chmod 000 $R/$P/.exograph/writes' 'chmod 755 $R/$P/.exograph/writes'
scase "sync/authors-unreadable" "$SN" 'chmod 000 $R/$P/.exograph/authors' 'chmod 755 $R/$P/.exograph/authors'
scase "sync/ulimit-n-12" "(ulimit -n 12; $SY)" ':' ':'
scase "sync/ulimit-n-20" "(ulimit -n 20; $SY)" ':' ':'
scase "first-index/none" "$SY" 'rm -rf $R/index' ':'
scase "first-index/root-ro" "$SY" 'rm -rf $R/index; chmod 555 $R' 'chmod 755 $R'
scase "first-index/ulimit-n-12" "(ulimit -n 12; $SY)" 'rm -rf $R/index' ':'
scase "first-index/search" 'call search "{\"query\":\"codetok1\"}"' 'rm -rf $R/index' ':'
scase "first-index/search-root-ro" 'call search "{\"query\":\"codetok1\"}"' 'rm -rf $R/index; chmod 555 $R' 'chmod 755 $R'
