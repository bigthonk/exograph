#!/usr/bin/env bash
# Audit P1, check 1.11 (nondeterministic output), on commit b0ae803.
#
#   bash docs/audits/2026-12-p1-evidence/11-answers.sh <exograph binary> [runs] [keep-dir]
#
# Builds one fixed root in a fresh `mktemp -d`: two code repositories with fixed commit
# dates (so their commit ids are the same on every machine), a merge and a rename, the
# twelve syntax fixtures of src/syntax/fixtures, packages and an HTTP route that link the
# two, a copy of fixtures/vault as the org vault, and a team and a person vault. Then:
#
#   phase A  the same index: every call of CALLS, `runs` times, each a new process
#            (`exograph call`), so each run has new std hash seeds;
#   phase B  `rm -rf index/` and `exograph sync --no-fetch`, then every call again,
#            `runs` times: a new index each time, built by the server's own threads.
#
# Each answer is compared byte for byte with the answer of the first run of phase A.
# Phase A compares every answer as it is. Phase B compares `status` without
# `indexed_at` and `checked_at`, the times its index was built and its remote asked. The script prints one line per call, and exits 1
# when any answer differs (the defect: nondeterministic output), 0 when all runs are
# identical. With a keep-dir, the answers of run 1 are copied there, with the root's
# path replaced by <ROOT>, so two machines can be compared with `diff -r`.
set -u
BIN=${1:?usage: 11-answers.sh <exograph binary> [runs] [keep-dir]}
RUNS=${2:-20}
KEEP=${3:-}
case "$BIN" in /*) ;; *) BIN="$PWD/$BIN" ;; esac
HERE=$(cd "$(dirname "$0")" && pwd)
REPO=$(cd "$HERE/../../.." && pwd)
T=$(mktemp -d)
trap 'rm -rf "$T"' EXIT
export HOME="$T/home" GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null LC_ALL=C TZ=UTC
mkdir -p "$HOME"
G() { git -c init.defaultBranch=main -c user.name="Ada Example" -c user.email=ada@example.test \
        -c commit.gpgsign=false "$@"; }
N=0
commit() { # commit <dir> <message>: a commit at a fixed date, one day after the last
  N=$((N + 1))
  local when="2026-0$(( (N % 9) + 1 ))-1$(( N % 10 ))T12:00:00Z"
  (cd "$1" && G add -A && GIT_AUTHOR_DATE="$when" GIT_COMMITTER_DATE="$when" G commit -q -m "$2")
}

# ---- code repositories ----------------------------------------------------------------
P="$T/origin/payments"; W="$T/origin/web"
mkdir -p "$P/src" "$P/lib" "$W/src"
(cd "$P" && G init -q)
cat > "$P/Cargo.toml" <<'EOF'
[package]
name = "acme-payments"
version = "0.1.0"
EOF
cat > "$P/src/refund.rs" <<'EOF'
pub struct RefundService;
impl RefundService {
    pub fn issue(&self, amount: u64) -> u64 { retry(amount) }
    pub fn cancel(&self) {}
}
pub fn retry(n: u64) -> u64 { n }
EOF
cat > "$P/src/retry.rs" <<'EOF'
use crate::refund::retry;
pub fn backoff(n: u64) -> u64 { retry(n) + retry(n) }
pub fn issue() -> u64 { backoff(1) }
EOF
cat > "$P/src/server.rs" <<'EOF'
pub fn routes(app: &mut App) {
    app.get("/api/orders/{id}", get_order);
    app.post("/api/orders", create_order);
}
EOF
commit "$P" "payments: refunds and retries"
cp "$REPO"/src/syntax/fixtures/* "$P/lib/"
commit "$P" "payments: one sample per language"
(cd "$P" && G checkout -q -b side)
printf 'pub fn audit() -> u64 { 7 }\n' > "$P/src/audit.rs"
commit "$P" "side: audit"
(cd "$P" && G checkout -q main)
printf '// retries are capped at three\npub const CAP: u64 = 3;\n' > "$P/src/cap.rs"
commit "$P" "payments: retry cap"
N=$((N + 1))
(cd "$P" && GIT_AUTHOR_DATE="2026-07-01T12:00:00Z" GIT_COMMITTER_DATE="2026-07-01T12:00:00Z" \
  G merge -q --no-ff -m "merge side" side)
(cd "$P" && G mv src/cap.rs src/limits.rs)
printf 'pub fn issue_twice() -> u64 { issue() + issue() }\n' >> "$P/src/retry.rs"
commit "$P" "payments: rename cap to limits"

(cd "$W" && G init -q)
cat > "$W/Cargo.toml" <<'EOF'
[package]
name = "acme-web"
version = "0.1.0"

[dependencies]
acme-payments = "0.1"
EOF
cat > "$W/src/client.ts" <<'EOF'
export async function order(id: number) {
  return fetch("/api/orders/42");
}
export async function create() {
  return fetch("/api/orders", { method: "POST" });
}
EOF
commit "$W" "web: client"

# ---- root and vaults ------------------------------------------------------------------
R="$T/root"
mkdir -p "$R/vaults/team/payments/decisions" "$R/vaults/person/alex"
cat > "$R/exograph.toml" <<EOF
schema       = 2
organisation = "example"

[people.alex]
teams = ["payments"]

[people.priya]
teams = ["payments"]

[agents.claude-code]
kind  = "ai"
owner = "person:alex"

[[repo]]
url  = "file://$P"
id   = "example.test/acme/payments"
refs = ["HEAD"]

[[repo]]
url  = "file://$W"
id   = "example.test/acme/web"
refs = ["HEAD"]
EOF
cp -R "$REPO/fixtures/vault" "$R/vaults/org"
cat > "$R/vaults/team/payments/decisions/caps.md" <<'EOF'
---
title: Retry caps
type: decision
---
# Retry caps

## Observations

- [decision] Retries are capped at three code://example.test/acme/payments/src/retry.rs#backoff@0000000000000000000000000000000000000000 #stated (by:alex 2026-09-14) src:[[Payments sync 2026-09-14]] (2026-09-14)
- [fact] Refunds retry too #stated (by:alex 2026-09-15) (unsourced - owner fiat, standup) (2026-09-15)
- [fact] Retries are logged #stated (by:alex 2026-09-15) (unsourced - owner fiat, standup) (2026-09-15)

## Relations

- applies_to [[Payments Platform]]
- relates_to [[Retry policy]]
EOF
for i in 1 2 3 4 5 6; do
  cat > "$R/vaults/person/alex/retry-note-$i.md" <<EOF
---
title: Retry note $i
---
# Retry note $i

## Observations

- [fact] Retries retry retries #stated (by:alex 2026-10-0$i) (unsourced - owner fiat, notebook) (2026-10-0$i)

## Relations

- relates_to [[Retry caps]]
EOF
done
for v in org team/payments person/alex; do
  (cd "$R/vaults/$v" && G init -q) && commit "$R/vaults/$v" "vault $v"
done

AS=(--as agent:claude-code --for person:alex)
# The first sync fetches into the mirrors; every index compared is then built by
# `sync --no-fetch` from those mirrors, so all runs see the same state.
"$BIN" sync --root "$R" > "$T/sync.json" 2> "$T/sync.err" || { echo "sync failed:"; cat "$T/sync.err"; exit 2; }
rm -rf "$R/index"
"$BIN" sync --root "$R" --no-fetch > /dev/null 2> "$T/sync.err" || { echo "sync failed:"; cat "$T/sync.err"; exit 2; }

# ---- the calls ------------------------------------------------------------------------
CALLS=$(cat <<'EOF'
search	{"query":"retry"}
search	{"query":"retry","limit":3}
search	{"query":"retries capped","scope":["notes"],"verbosity":"detailed"}
search	{"query":"fn","scope":["code"],"lang":["rust","python","go"],"limit":200}
search	{"query":"retry","scope":["notes"],"kind":["fact","decision"]}
search	{"query":"retry","verbosity":"detailed"}
search	{"query":"retries","scope":["notes"]}
search	{"query":"retries","scope":["notes"],"limit":2}
search	{"query":"retry","scope":["code"],"mode":"literal","limit":200}
search	{"query":"fn [a-z]+","scope":["code"],"mode":"regex","limit":200}
search	{"query":"retry","scope":["commits"]}
search	{"query":"retry","scope":["diffs"]}
search	{"query":"retry","group_by":"path"}
search	{"query":"retry","group_by":"lang"}
search	{"query":"retry","group_by":"repo"}
search	{"query":"retry","group_by":"author","scope":["notes"]}
search	{"query":"the","scope":["code","notes","commits"],"limit":200}
read	{"repo":"example.test/acme/payments","path":"src/retry.rs"}
read	{"repo":"example.test/acme/payments","path":"src/refund.rs","symbol":"RefundService"}
read	{"repo":"example.test/acme/payments","commit":"HEAD"}
read	{"note":"Retry caps","vault":"team/payments"}
read	{"note":"projects/payments-platform.md","vault":"org","verbosity":"detailed"}
symbol	{"op":"outline","repo":["example.test/acme/payments"],"path":"lib/sample.py"}
symbol	{"op":"outline","repo":["example.test/acme/payments"],"path":"lib/Sample.java"}
symbol	{"op":"outline","repo":["example.test/acme/payments"],"path":"lib/sample.tsx"}
symbol	{"op":"outline","repo":["example.test/acme/payments"],"path":"src/refund.rs"}
symbol	{"op":"definitions","name":"issue"}
symbol	{"op":"references","name":"retry"}
symbol	{"op":"callers","name":"retry","depth":3}
symbol	{"op":"callees","name":"issue_twice","depth":3}
map	{}
map	{"node":"example.test/acme/payments"}
map	{"node":"example.test/acme/payments","verbosity":"detailed","budget_tokens":20000}
history	{"op":"log","repo":["example.test/acme/payments"]}
history	{"op":"log","repo":["example.test/acme/payments"],"path":"src/retry.rs"}
history	{"op":"blame","repo":["example.test/acme/payments"],"path":"src/retry.rs"}
history	{"op":"pickaxe","repo":["example.test/acme/payments"],"query":"retry"}
history	{"op":"activity","group_by":"path"}
history	{"op":"activity","group_by":"author"}
history	{"op":"activity","group_by":"month"}
history	{"op":"activity","group_by":"kind"}
history	{"op":"log","repo":["example.test/acme/payments"],"first_parent":true}
history	{"op":"log","repo":["example.test/acme/payments"],"path":"src/limits.rs"}
links	{"repo":"example.test/acme/web"}
links	{"repo":"example.test/acme/payments","depth":3}
links	{"repo":"example.test/acme/payments","group_by":"kind"}
links	{"note":"Retry caps","vault":"team/payments"}
links	{"note":"Payments Platform","vault":"org","depth":2}
links	{"note":"Payments Platform","vault":"org","group_by":"drift"}
status	{}
status	{"verbosity":"detailed"}
EOF
)
NCALLS=$(printf '%s\n' "$CALLS" | wc -l | tr -d ' ')

# The clock fields of status, one per line in its pretty-printed JSON: removed before
# phase B compares it.
strip_clock() { sed -E '/^ *"(indexed_at|checked_at)": /d'; }

run_calls() { # run_calls <dir>
  mkdir -p "$1"
  local i=0 tool args
  while IFS=$'\t' read -r tool args; do
    i=$((i + 1))
    "$BIN" call --root "$R" "${AS[@]}" "$tool" "$args" > "$1/$i.out" 2> "$1/$i.err"
    echo "exit $?" >> "$1/$i.err"
    if [ "$tool" = status ]; then strip_clock < "$1/$i.out" > "$1/$i.cmp"; else cp "$1/$i.out" "$1/$i.cmp"; fi
  done <<< "$CALLS"
}

run_calls "$T/A1"
fail=0
declare -a DIFFS
for i in $(seq 1 "$NCALLS"); do DIFFS[$i]=0; done
compare() { # compare <dir> <label> <out|cmp>
  local i
  for i in $(seq 1 "$NCALLS"); do
    if ! cmp -s "$T/A1/$i.$3" "$1/$i.$3" || ! cmp -s "$T/A1/$i.err" "$1/$i.err"; then
      DIFFS[$i]=$((DIFFS[$i] + 1))
      if [ ! -e "$T/first-diff-$i" ]; then
        { echo "== call $i, $2"; diff "$T/A1/$i.$3" "$1/$i.$3" | head -20;
          diff "$T/A1/$i.err" "$1/$i.err" | head -5; } > "$T/first-diff-$i"
      fi
    fi
  done
}
for r in $(seq 2 "$RUNS"); do run_calls "$T/A$r"; compare "$T/A$r" "phase A run $r" out; rm -rf "$T/A$r"; done
for r in $(seq 1 "$RUNS"); do
  rm -rf "$R/index"
  "$BIN" sync --root "$R" --no-fetch > /dev/null 2> "$T/resync.err" || { echo "resync $r failed"; cat "$T/resync.err"; exit 2; }
  run_calls "$T/B$r"; compare "$T/B$r" "phase B run $r" cmp; rm -rf "$T/B$r"
done

echo "root built; $NCALLS calls; phase A: $RUNS runs on one index; phase B: $RUNS fresh indexes"
i=0
while IFS=$'\t' read -r tool args; do
  i=$((i + 1))
  bytes=$(wc -c < "$T/A1/$i.out" | tr -d ' ')
  ex=$(tail -1 "$T/A1/$i.err")
  same=$(( 2 * RUNS - 1 - DIFFS[$i] ))
  printf '%2d  %-8s %-6s %7s bytes  identical %d of %d  %s\n' "$i" "$tool" "$ex" "$bytes" "$same" $((2 * RUNS - 1)) "$args"
  [ "${DIFFS[$i]}" -eq 0 ] || fail=1
done <<< "$CALLS"
for f in "$T"/first-diff-*; do [ -e "$f" ] && cat "$f"; done
if [ -n "$KEEP" ]; then
  mkdir -p "$KEEP"
  for f in "$T"/A1/*; do sed "s#$T#<ROOT>#g" "$f" > "$KEEP/$(basename "$f")"; done
  printf '%s\n' "$CALLS" > "$KEEP/CALLS.tsv"
fi
if [ "$fail" -ne 0 ]; then echo "DEFECT: some answers differ between runs"; exit 1; fi
echo "PASS: every answer identical in all $((2 * RUNS)) runs (status in phase B without its two clock fields)"
exit 0
