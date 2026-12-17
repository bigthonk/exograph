# Audit P0 check 0.12 run B (12b): fault-injection driver, commit 82c8c3f. Scratch tooling kept so the
# matrix in 12b-fault-matrix.tsv can be rerun. Run from a scratch directory holding copies of every
# 12b-driver-* file, with B=<exograph binary> and W=<that directory> exported:
#   bash 12b-driver-template.sh && bash 12b-driver-append.sh && bash 12b-driver-sync.sh
#   bash 12b-driver-hosted.sh; GAP=0 bash 12b-driver-abandon.sh
# Results go to $W/results.tsv and $W/results_sync.tsv. chmod is used only under $W/cases.
# 12b-driver-run.sh: fault matrix driver. source 12b-driver-lib.sh first.
. ./12b-driver-lib.sh
OUT="$W/results.tsv"
summ() { python3 -I -c '
import json,sys
t=sys.stdin.read()
try:
  d=json.loads(t[t.index("{"):])
  if "error" in d: print("error "+d["error"]["code"]+": "+d["error"]["message"][:160].replace("\t"," ").replace("\n"," "))
  elif "ok" in d and not d["ok"]: print("ok=false "+json.dumps(d)[:200])
  else: print("success "+ ("write_id="+d["write_id"] if "write_id" in d else json.dumps(d)[:120]))
except Exception: print("raw: "+t.strip().replace("\t"," ").replace("\n"," | ")[:200])
'; }
diffm() { diff <(echo "$1") <(echo "$2") | grep '^[<>]' | awk -F'\t' '{print $1}' | sed 's/^< /-/; s/^> /+/' | grep -v 'index/\|\.sqlite' | tr '\n' ' '; }
diffidx() { diff <(echo "$1") <(echo "$2") | grep '^[<>]' | awk -F'\t' '{print $1}' | sed 's/^< /-/; s/^> /+/' | grep 'index/' | tr '\n' ' '; }
# case <name> <op-snippet> <fault-snippet> <restore-snippet> [prefix-for-binary]
case_() {
  local name="$1" op="$2" fault="$3" restore="$4"
  fresh "$name"; TOKEN="tok$(echo "$name" | shasum | cut -c1-10)"
  eval "$PRE" 2>/dev/null
  local before; before=$(manifest "$R")
  eval "$fault"
  local outp ex; outp=$(eval "$op" 2>"$C/stderr"); ex=$?
  eval "$restore"
  local after; after=$(manifest "$R")
  local ans; ans=$(echo "$outp" | summ)
  [ -z "$outp" ] && ans="no stdout; stderr: $(head -c 200 "$C/stderr" | tr '\n\t' '  ')"
  local cons1; cons1=$(python3 -I 12b-driver-check.py "$R")
  local tokfile; tokfile=$(grep -rl "$TOKEN" "$R/vaults" 2>/dev/null | grep -v '/.git/' | sed "s#$R/##" | tr '\n' ' ')
  # follow-up: next ordinary call, then sync
  local f1; f1=$(call note_append "{\"note\":\"projects/after.md\",\"title\":\"A\",\"observations\":[$(obs afterwrite)]}" 2>&1 | summ)
  local f2; f2=$("$B" sync --root "$R" --no-fetch 2>&1 | summ)
  local cons2; cons2=$(python3 -I 12b-driver-check.py "$R")
  local found; found=$(call search "{\"query\":\"$TOKEN\"}" 2>&1 | grep -c '"line_id"')
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$name" "$ans" "$ex" "$(diffm "$before" "$after")" "$(diffidx "$before" "$after")" "$tokfile" "$cons1" "$f1" "$f2" "$cons2" "$found" "$(head -c 300 "$C/stderr" | tr '\n\t' '  ')" >> "$OUT"
}
P=vaults/person/alex
