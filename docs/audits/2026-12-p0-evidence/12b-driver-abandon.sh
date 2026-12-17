# Audit P0 check 0.12 run B (12b): fault-injection driver, commit 82c8c3f. Scratch tooling kept so the
# matrix in 12b-fault-matrix.tsv can be rerun. Run from a scratch directory holding copies of every
# 12b-driver-* file, with B=<exograph binary> and W=<that directory> exported:
#   bash 12b-driver-template.sh && bash 12b-driver-append.sh && bash 12b-driver-sync.sh
#   bash 12b-driver-hosted.sh; GAP=0 bash 12b-driver-abandon.sh
# Results go to $W/results.tsv and $W/results_sync.tsv. chmod is used only under $W/cases.
. ./12b-driver-lib.sh; P=vaults/person/alex
trial() {
  fresh "abandon$1"; N=$R/$P/projects/p.md
  chmod 555 $R/$P/projects; A=$(call note_append "{\"note\":\"projects/p.md\",\"expected_checksum\":\"$(cks $N)\",\"observations\":[$(obs 'retry me')]}" 2>/dev/null | grep -c internal); chmod 755 $R/$P/projects
  sleep $2
  M=$("$B" call --root $R --as agent:tbot --for person:alex note_append "{\"note\":\"projects/p.md\",\"expected_checksum\":\"$(cks $N)\",\"observations\":[$(obs 'other writer')]}" | python3 -I -c 'import json,sys;print(json.load(sys.stdin)["write_id"])')
  sleep $2
  T=$(call note_append "{\"note\":\"projects/p.md\",\"expected_checksum\":\"$(cks $N)\",\"observations\":[$(obs 'retry me')]}" | python3 -I -c 'import json,sys;print(json.load(sys.stdin)["write_id"])')
  AB=$(ls $R/$P/.exograph/writes/2026-12/ | sed 's/.jsonl//' | grep -vE "^(3011443cd45f|${M%.1}|${T%.1})$")
  "$B" sync --root $R --no-fetch >/dev/null
  mkdir -p $W/q$1; cp $R/index/catalog-v1.sqlite* $W/q$1/
  python3 -I -c "
import sqlite3,sys
c=sqlite3.connect(sys.argv[1]); a,m,t=sys.argv[2:5]
ws={r[0] for r in c.execute('select id from write')}
ob={r[0]:r[1] for r in c.execute('select line,write_id from obs')}
print('trial', sys.argv[5], 'abandoned=%s other=%s retry=%s'%(a,m,t), 'other-write-indexed=%s'%(m in ws), 'abandoned-indexed=%s'%(a+'.1' in ws), 'retry-indexed=%s'%(t in ws), 'obs13=%s obs14=%s'%(ob.get(13),ob.get(14)))
" $W/q$1/catalog-v1.sqlite "$AB" "$M" "$T" "$1"
}
for i in 11 12 13 14; do trial $i ${GAP:-0}; done
