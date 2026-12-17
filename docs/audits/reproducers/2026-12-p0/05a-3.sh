#!/usr/bin/env bash
# Audit P0, check 0.5 run A, finding P0-05a-3, commit 82c8c3f.
#
# "Git durability decided": the spec asks that the server decide how hard git's own
# writes are flushed (core.fsync, core.fsyncMethod). This script lets the server
# create a vault and make a hosted commit, with git's own trace of every command it
# ran, and prints: the git commands, whether any carries an fsync setting, and what
# the vault's git configuration says. git's default (`git help config`, core.fsync)
# is "committed,-loose-object": loose objects, which is what a commit of a few notes
# writes, are not flushed, and refs are not flushed.
#
#   usage: 05a-3.sh <path to the exograph binary>
#   exit 1: the defect reproduces (no git command of the server and no setting of
#           the vault decides core.fsync or core.fsyncMethod)
#   exit 0: it does not
set -u
bin=${1:?usage: 05a-3.sh <path to the exograph binary>}
case "$bin" in /*) ;; *) bin="$PWD/$bin" ;; esac
work=$(mktemp -d)
server=
cleanup() {
  if [ -n "$server" ]; then kill "$server" 2>/dev/null; wait "$server" 2>/dev/null; fi
  rm -rf "$work"
}
trap cleanup EXIT
cd "$work" || exit 2
mkdir root
printf 'schema = 2\norganisation = "larkspur"\n\n[people.alice]\n\n[hosted]\ncommit_seconds = 1\n' > root/exograph.toml
vault=root/vaults/person/alice
export GIT_TRACE="$work/git-trace.txt"

# 1. A local write creates the vault: the server runs git init.
"$bin" call --root "$work/root" --as person:alice note_append \
  '{"note":"a.md","title":"A","observations":[{"category":"fact","text":"one","provenance":"stated","unsourced":"the audit"}]}' \
  > first.json 2> first.err || { echo "setup failed:"; cat first.err; exit 2; }

# 2. The hosted server (127.0.0.1, a port the system picks) commits the vault at its
#    first tick. It is stopped as soon as the commit is there.
"$bin" serve --root "$work/root" --http 127.0.0.1:0 < /dev/null > /dev/null 2> serve.err &
server=$!
tries=0
until env -u GIT_TRACE git -C "$vault" rev-parse -q --verify HEAD > /dev/null 2>&1; do
  tries=$((tries + 1))
  if [ "$tries" -gt 600 ]; then echo "no commit after 120 seconds"; cat serve.err; exit 2; fi
  perl -e 'select(undef, undef, undef, 0.2)'
done
kill "$server"; wait "$server" 2>/dev/null; server=
unset GIT_TRACE

echo "git commands the server ran (git's own trace, the root shown as .):"
grep -E 'trace: (built-in|exec):' git-trace.txt | sed -E "s#$work#.#g; s#^[0-9:. ]*[a-z.]+:[0-9]+ +##" | sort | uniq -c
passed=$(grep -ci 'fsync' git-trace.txt)
echo "trace lines that name fsync: $passed"
echo "the vault's own git configuration (.git/config):"
git -C "$vault" config --local --list | sed 's/^/  /'
local_set=$(git -C "$vault" config --local --get-regexp '^core\.fsync' | wc -l | tr -d ' ')
echo "core.fsync or core.fsyncMethod set in the vault: $local_set"
echo "commits in the vault: $(git -C "$vault" rev-list --count HEAD)"
echo "loose object files written for them: $(find "$vault/.git/objects" -type f -not -path '*/pack/*' -not -path '*/info/*' | wc -l | tr -d ' ')"
if [ "$passed" = 0 ] && [ "$local_set" = 0 ]; then
  echo "REPRODUCED: nothing the server runs or sets decides how git flushes the vault's objects and refs"
  exit 1
fi
echo "not reproduced: a setting decides git's durability"
exit 0
