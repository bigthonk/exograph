#!/usr/bin/env bash
# Audit P1 finding P1-04-1, on commit b0ae803: a server stopped by SIGTERM or SIGINT
# while it clones a repository leaves its git clone running, and the clone's
# temporary directory stays in mirrors/ for good.
#
#   04-1.sh <path to the exograph binary>
#
# Needs bash, git, perl and mkfifo. Works in a mktemp -d directory, binds 127.0.0.1 on
# a port the system picks, and stops every process it started.
#
# The root tracks one repository whose URL is ssh://. GIT_SSH_COMMAND, one of the
# variables the server passes to git, names a stand-in for ssh: it waits 3 seconds,
# the way a slow remote does, and then serves a small local repository with
# `git upload-pack`. So the server's first index pass is a `git clone` that takes a
# few seconds. While git waits, the script stops the server:
#
#   stdio-EOF     exograph serve, standard input closed (the control: the server's
#                 own shutdown path, which stops git and removes the clone)
#   stdio-TERM    exograph serve, SIGTERM to the server's process
#   stdio-INT     exograph serve, SIGINT to the server's process
#   http-TERM     exograph serve --http 127.0.0.1:0, SIGTERM
#   http-INT      exograph serve --http 127.0.0.1:0, SIGINT
#
# A shell without job control starts background commands with SIGINT ignored, which
# the server would inherit; each server is therefore started through perl, which sets
# SIGINT back to its default before it execs the server, as a terminal or an MCP
# client would have it.
#
# For each case it prints how the server ended and how long that took, whether its
# git child is still running half a second later, whether a second server started
# then becomes the indexer (the lock files are released), and, once the first git
# has ended and the second server has cloned the repository, which entries
# mirrors/example.test/acme/ holds.
#
# The defect: after a signal, git outlives the server and finishes its clone into
# mirrors/<id>.cloning-<pid>, which nothing removes: a server deletes only a leftover
# named with its own process id. Exits 1 when that happens in any signal case, 0 when
# no case leaves a git process or a directory behind.
set -u
BIN=${1:?usage: 04-1.sh <path to the exograph binary>}
BIN=$(cd "$(dirname "$BIN")" && pwd)/$(basename "$BIN")
WORK=$(mktemp -d)
STARTED=()
cleanup() {
  local pid f
  for pid in "${STARTED[@]+"${STARTED[@]}"}"; do kill -9 "$pid" 2>/dev/null; done
  for f in "$WORK"/*/pids; do
    [ -f "$f" ] || continue
    for pid in $(cat "$f"); do kill -9 "$pid" 2>/dev/null; done
  done
  rm -rf "$WORK"
}
trap cleanup EXIT

export GIT_CONFIG_NOSYSTEM=1
git init -q "$WORK/src"
git -C "$WORK/src" -c user.name=audit -c user.email=audit@example.test \
  commit -q --allow-empty -m "one commit"

now_ms() { perl -MTime::HiRes=time -e 'printf "%d\n", time * 1000'; }
alive() { kill -0 "$1" 2>/dev/null; }
# perl code that sets SIGINT and SIGQUIT to their defaults and execs its arguments (see
# above). It is run directly, not from a shell function, so that $! is the server's pid.
DEFAULT_SIGNALS='$SIG{INT} = "DEFAULT"; $SIG{QUIT} = "DEFAULT"; exec @ARGV or die "exec: $!"'

# wait_for <seconds> <command...>: true once the command succeeds.
wait_for() {
  local limit=$1; shift
  local i
  for i in $(seq 1 $((limit * 10))); do
    "$@" && return 0
    sleep 0.1
  done
  return 1
}

# wait_end <pid> <seconds>: sets STATUS to the pid's exit status, or to "running" when
# it has not ended after <seconds>. Run in this shell, the parent of <pid>.
wait_end() {
  local pid=$1 limit=$2
  if wait_for "$limit" bash -c "! kill -0 $pid 2>/dev/null"; then
    wait "$pid" 2>/dev/null
    STATUS=$?
  else
    STATUS=running
  fi
}

leftovers_total=0
orphans_total=0
signal_cases=0

run_case() {
  local name=$1 transport=$2 stop=$3
  local dir="$WORK/$name"
  local root="$dir/root"
  mkdir -p "$root"
  # The stand-in for ssh. git starts it with a cleared environment, so it is told
  # nothing through variables: the paths are written into it. It records git's pid.
  printf '#!/bin/sh\necho "$PPID" >> %s/pids\nsleep 3\nexec git upload-pack %s/src\n' \
    "$dir" "$WORK" > "$dir/ssh.sh"
  chmod +x "$dir/ssh.sh"
  printf 'schema = 2\norganisation = "acme"\n\n[people.alex]\n\n[agents.bot-a]\nowner = "person:alex"\n\n[[repo]]\nurl = "ssh://git.invalid/acme/payments.git"\nid = "example.test/acme/payments"\nrefs = ["HEAD"]\n' \
    > "$root/exograph.toml"

  local pid
  if [ "$transport" = stdio ]; then
    mkfifo "$dir/in"
    GIT_SSH_COMMAND="$dir/ssh.sh" perl -e "$DEFAULT_SIGNALS" "$BIN" serve --root "$root" \
      --as agent:bot-a --for person:alex < "$dir/in" > "$dir/out" 2> "$dir/err" &
    pid=$!
    exec 3> "$dir/in"
  else
    GIT_SSH_COMMAND="$dir/ssh.sh" perl -e "$DEFAULT_SIGNALS" "$BIN" serve --root "$root" \
      --http 127.0.0.1:0 < /dev/null > "$dir/out" 2> "$dir/err" &
    pid=$!
  fi
  STARTED+=("$pid")
  if ! wait_for 120 test -s "$dir/pids"; then
    echo "$name: git never started the remote helper; stderr:"; sed "s#$WORK#<work>#g" "$dir/err"
    exec 3>&- 2>/dev/null
    return
  fi
  local git_pid
  git_pid=$(head -1 "$dir/pids")
  local t0
  t0=$(now_ms)
  if [ "$stop" = EOF ]; then
    exec 3>&-
  else
    kill -s "$stop" "$pid"
  fi
  wait_end "$pid" 60
  local status=$STATUS
  local took=$(( $(now_ms) - t0 ))
  exec 3>&- 2>/dev/null
  if [ "$status" = running ]; then
    echo "$name: the server was still running 60 s after the stop; killing it"
    kill -9 "$pid" 2>/dev/null
  fi
  sleep 0.5
  local orphan=no
  if alive "$git_pid"; then orphan=yes; fi

  # A second server on the same root, while the first one's git may still run.
  mkfifo "$dir/in2"
  GIT_SSH_COMMAND="$dir/ssh.sh" perl -e "$DEFAULT_SIGNALS" "$BIN" serve --root "$root" \
    --as agent:bot-a --for person:alex < "$dir/in2" > "$dir/out2" 2> "$dir/err2" &
  local second=$!
  STARTED+=("$second")
  exec 4> "$dir/in2"
  wait_for 60 grep -q 'serving' "$dir/err2"
  local role
  role=$(grep -o 'as [a-z]*$' "$dir/err2" | head -1)
  wait_for 120 test -f "$root/mirrors/example.test/acme/payments.git/HEAD"
  # The first server's git ends by itself once its clone is done.
  wait_for 60 bash -c "! kill -0 $git_pid 2>/dev/null"
  exec 4>&-
  wait_end "$second" 60
  kill -9 "$second" 2>/dev/null
  local left n_left
  left=$(cd "$root/mirrors/example.test/acme" 2>/dev/null && ls -a | grep -v '^\.\.\?$' | tr '\n' ' ')
  n_left=$(cd "$root/mirrors/example.test/acme" 2>/dev/null && ls -a | grep -c '\.cloning-')
  echo "$name: server ended with status $status, $took ms after the stop;" \
    "its git still running 0.5 s later: $orphan; a second server serves $role;" \
    "mirrors/example.test/acme/ then holds: $left"
  if [ "$stop" != EOF ]; then
    signal_cases=$((signal_cases + 1))
    if [ "$orphan" = yes ]; then orphans_total=$((orphans_total + 1)); fi
    leftovers_total=$((leftovers_total + n_left))
  elif [ "$orphan" = yes ] || [ "$n_left" -gt 0 ]; then
    echo "$name: the control case left something behind too"
    orphans_total=$((orphans_total + 1))
    leftovers_total=$((leftovers_total + n_left))
  fi
}

run_case stdio-EOF stdio EOF
run_case stdio-TERM stdio TERM
run_case stdio-INT stdio INT
run_case http-TERM http TERM
run_case http-INT http INT

echo "04-1: in $signal_cases signal cases, git outlived the server $orphans_total times;" \
  "clone directories left in mirrors/: $leftovers_total"
if [ "$orphans_total" -gt 0 ] || [ "$leftovers_total" -gt 0 ]; then
  echo "04-1: the defect reproduces"
  exit 1
fi
echo "04-1: the defect does not reproduce"
exit 0
