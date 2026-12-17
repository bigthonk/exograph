#!/usr/bin/env bash
# Audit P0, check 0.5 run B (tag 05b), on commit 82c8c3f: finding P0-05b-1, a focused
# kill sweep.
#
# The first write to a root makes the vault's directory and then runs `git init` in it
# (src/vault/append.rs, create_vault). A writer killed with SIGKILL after the directory
# exists and before git has made `.git` leaves a vault directory with no repository.
# Every later write sees that the directory exists, writes into it and never runs
# `git init` again; a hosted server never commits such a vault (05b-3.sh part 2a).
#
# Per kill: a new root, one `exograph call note_append` that creates the vault, SIGKILL
# after a delay. Pass 1 finds where the kills change from "no vault yet" to "a vault with
# .git" (coarse steps); pass 2 sweeps that region in 20 microsecond steps until the
# budget is spent. After a kill that left a vault without .git (git, a child of the
# writer, is given 3 s to finish), the next ordinary write is run and the vault checked
# again.
#
# usage:  05b-5.sh <path to the exograph binary> [kills in pass 2, default 600]
# Exits 1 when a kill left a vault that the next successful write did not make a git
# repository (the defect), 0 when no kill did.
set -u
BIN="${1:?usage: $0 <path to the exograph binary> [kills]}"
N="${2:-600}"
case "$BIN" in /*) ;; *) BIN="$(cd "$(dirname "$BIN")" && pwd)/$(basename "$BIN")" ;; esac
[ -x "$BIN" ] || { echo "not an executable: $BIN" >&2; exit 2; }
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

python3 - "$BIN" "$N" "$WORK" <<'PY'
import collections
import json
import os
import signal
import subprocess
import sys
import time

BIN, N, WORK = sys.argv[1], int(sys.argv[2]), sys.argv[3]
WHO = ["--as", "agent:claude-code", "--for", "person:alex"]
CONFIG = 'schema = 2\norganisation = "alex"\n\n[people.alex]\n\n[agents.claude-code]\nowner = "person:alex"\n'
VAULT = "vaults/person/alex"
count = [0]


def obs(text):
    return {"category": "fact", "text": text, "provenance": "stated", "unsourced": "agent"}


def args(title):
    return ["call"] + WHO + ["note_append", json.dumps(
        {"note": "projects/p.md", "title": title, "observations": [obs("first line")]})]


def one(delay):
    count[0] += 1
    root = os.path.join(WORK, "r%d" % count[0])
    os.makedirs(root)
    with open(os.path.join(root, "exograph.toml"), "w") as f:
        f.write(CONFIG)
    cmd = [BIN, "call", "--root", root] + args("P")[1:]
    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    started = time.perf_counter()
    wait = started + delay - time.perf_counter()
    if wait > 0:
        time.sleep(wait)
    try:
        proc.send_signal(signal.SIGKILL)
    except ProcessLookupError:
        pass
    proc.wait()
    vault = os.path.join(root, VAULT)
    git = os.path.join(vault, ".git")
    deadline = time.perf_counter() + 3.0
    while os.path.isdir(vault) and not os.path.isfile(os.path.join(git, "HEAD")) and time.perf_counter() < deadline:
        time.sleep(0.05)
    if not os.path.isdir(vault):
        state = "no vault"
    elif not os.path.exists(git):
        state = "vault without .git"
    elif not os.path.isfile(os.path.join(git, "HEAD")):
        state = "vault with a partial .git"
    else:
        state = "vault with .git"
    after = None
    if state not in ("no vault", "vault with .git"):
        done = subprocess.run([BIN, "call", "--root", root] + args("P")[1:], capture_output=True)
        listed = os.listdir(vault)
        after = "next write exit %d; .git after it: %s; vault holds %s" % (
            done.returncode, "yes" if os.path.isfile(os.path.join(git, "HEAD")) else "no", sorted(listed))
    else:
        # Keep the disk small: this root says nothing more. git init, a child of the
        # killed writer, may still be filling .git: what it adds later goes with WORK.
        subprocess.run(["rm", "-rf", root], stderr=subprocess.DEVNULL)
    return state, after


table = collections.Counter()
hits = []
print("pass 1: coarse sweep, 0 to 60 ms in 0.5 ms steps", flush=True)
last_none, first_git = 0.0, None
for i in range(121):
    delay = i * 0.0005
    state, after = one(delay)
    table[state] += 1
    if state == "no vault":
        last_none = max(last_none, delay)
    elif state == "vault with .git" and first_git is None:
        first_git = delay
    if after:
        hits.append((delay, state, after))
low = max(min(last_none, first_git or last_none) - 0.002, 0.0)
high = max(last_none, first_git or 0.0) + 0.002
print("pass 2: %d kills from %.2f to %.2f ms, cycling in 20 microsecond steps" % (N, low * 1e3, high * 1e3), flush=True)
steps = max(int((high - low) / 0.00002), 1)
for i in range(N):
    delay = low + (i % steps) * 0.00002
    state, after = one(delay)
    table[state] += 1
    if after:
        hits.append((delay, state, after))

total = sum(table.values())
print()
print("%d kills of a first write:" % total)
for key, n in sorted(table.items()):
    print("  %5d  %s" % (n, key))
bad = [h for h in hits if "exit 0; .git after it: no" in h[2]]
for delay, state, after in hits:
    print("  delay %.3f ms: %s; %s" % (delay * 1e3, state, after))
print()
if bad:
    print("DEFECT: %d of %d kills left a vault without a repository that the next successful write did not repair"
          % (len(bad), total))
    sys.exit(1)
print("no kill left a vault without a repository")
PY
