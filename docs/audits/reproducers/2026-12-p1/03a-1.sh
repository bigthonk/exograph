#!/usr/bin/env bash
# Audit P1, finding P1-03a-1 (check 1.3, cancellation), commit b0ae803.
#
# A stdio client sends note_append and then closes standard input, which is how an MCP
# client ends a session. While the call waits for the root's write lock (held here by
# another writer, a perl one-liner), the server exits after about five seconds with
# status 0. The write is abandoned: no answer, and, when the lock is freed just before
# the exit, a half-made write (a write-log line without its note, or a temporary file
# that was never renamed).
#
# Usage: 03a-1.sh <path to the exograph binary>   (needs bash, perl and git)
# Exits 1 when the defect reproduces, 0 when it does not.
# With SWEEP=1 it also frees the lock at a range of moments around the exit and prints
# what each run left; that part is timing-dependent and does not change the exit code.
set -u
BIN=${1:?usage: 03a-1.sh <exograph binary>}
case "$BIN" in /*) ;; *) BIN="$PWD/$BIN" ;; esac
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT

# One session: hold the lock for $1 seconds from just before the call, close stdin
# right after sending it. Prints one line: answered, log lines, note, leftovers, exit.
run() {
  hold=$1; n=$2
  dir="$WORK/run$n"; root="$dir/root"
  mkdir -p "$root"
  printf 'schema = 2\norganisation = "o"\n\n[people.alice]\n' >"$root/exograph.toml"
  mkfifo "$dir/in"
  # The other writer: takes <root>/.lock the way the server does (flock), holds it.
  perl -e 'open(F, ">>", $ARGV[0]) or die; flock(F, 2) or die; print "locked\n"; $| = 1;
           select(undef, undef, undef, $ARGV[1]);' "$root/.lock" "$hold" >"$dir/locker" &
  locker=$!
  while ! grep -q locked "$dir/locker" 2>/dev/null; do sleep 0.05; done
  "$BIN" serve --root "$root" --as person:alice <"$dir/in" >"$dir/out" 2>"$dir/err" &
  server=$!
  exec 3>"$dir/in"
  start=$(perl -MTime::HiRes=time -e 'printf "%.2f", time')
  printf '%s\n' \
    '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"repro","version":"1"}}}' \
    '{"jsonrpc":"2.0","method":"notifications/initialized"}' \
    '{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"note_append","arguments":{"note":"m.md","title":"M","observations":[{"category":"fact","text":"written at end of input","provenance":"stated","unsourced":"repro"}]}}}' >&3
  sleep 0.3
  exec 3>&-                      # the client ends the session
  wait "$server"; status=$?
  end=$(perl -MTime::HiRes=time -e 'printf "%.2f", time')
  wait "$locker" 2>/dev/null
  vault="$root/vaults/person/alice"
  answered=no; grep -q '"id":2' "$dir/out" && answered=yes
  lines=$(cat "$vault"/.exograph/writes/*/*.jsonl 2>/dev/null | wc -l | tr -d ' ')
  note=no; grep -q 'written at end of input' "$vault/m.md" 2>/dev/null && note=yes
  left=$(ls -A "$vault" 2>/dev/null | grep -v -e '^\.git$' -e '^\.exograph$' -e '^m\.md$' | tr '\n' ' ')
  echo "lock held ${hold}s: exit status $status after $(perl -e "printf '%.1f', $end - $start")s; answered=$answered log_lines=$lines note_written=$note leftovers=[${left}]"
  LAST="$answered $note"
}

echo "== lock held 12 s (the write's own wait is 30 s)"
run 12 0
case "$LAST" in
  "yes yes") verdict=0 ;;
  *) verdict=1 ;;
esac

if [ "${SWEEP:-0}" = 1 ]; then
  echo "== lock freed around the moment of exit (timing-dependent)"
  i=1
  for hold in 4.9 $(perl -e 'printf "%.2f ", 5.15 + $_ / 100 for 0 .. 20') 5.6; do
    run "$hold" "$i"; i=$((i + 1))
  done
fi

if [ "$verdict" = 1 ]; then
  echo "REPRODUCED: the server exited at end of input without finishing or answering the write"
else
  echo "not reproduced: the write was finished and answered before exit"
fi
exit "$verdict"
