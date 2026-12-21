#!/bin/bash
# Records a clone and then a fetch of exo_fetch (examples/record.rs) against
# `git http-backend` behind exo_smart's gen/server.py, on a small repository made with
# fixed names and dates, and writes src/tests/vectors.rs. Between the two, upstream
# moves main, deletes a branch and a tag, adds a tag and points HEAD elsewhere. Run
# from the crate directory, inside the rattle/rust/ cargo workspace:
#   bash gen/record.sh > src/tests/vectors.rs
# Needs git and python3. Stops only the server it started.
set -euo pipefail
dir=$(mktemp -d)
export GIT_AUTHOR_NAME=Test GIT_AUTHOR_EMAIL=test@example.test GIT_COMMITTER_NAME=Test \
  GIT_COMMITTER_EMAIL=test@example.test GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1
at() { export GIT_AUTHOR_DATE="$1" GIT_COMMITTER_DATE="$1"; }
git init -q -b main "$dir/work"
cd "$dir/work"
for i in 1 2 3 4 5; do
  at "2030-01-0${i}T00:00:00Z"
  python3 -c "
import sys
print('\n'.join('line %d' % n for n in range(100)))
print('\n'.join('change %d' % k for k in range(int(sys.argv[1]))))" "$i" > a.txt
  git add a.txt && git commit -q -m "commit $i"
done
git branch dev HEAD~2
git tag -a v1 -m 'version one' HEAD~3
git tag light HEAD~1
git notes add -m 'a note' HEAD
cd - > /dev/null
git clone -q --bare --no-local "$dir/work" "$dir/repo.git"
git -C "$dir/repo.git" fetch -q "$dir/work" 'refs/notes/*:refs/notes/*'
git -C "$dir/repo.git" update-ref refs/pull/1/head HEAD~1
git -C "$dir/repo.git" symbolic-ref HEAD refs/heads/dev
cargo build -q --example record
bin=$(cargo metadata --format-version 1 --no-deps | python3 -c 'import json,sys; print(json.load(sys.stdin)["target_directory"])')/debug/examples/record
port=$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1])')
python3 ../exo_smart/gen/server.py "$port" "$dir" > "$dir/server.log" 2>&1 &
pid=$!
for _ in $(seq 1 50); do (echo > /dev/tcp/127.0.0.1/$port) 2>/dev/null && break; sleep 0.1; done
refs() { git -C "$1" for-each-ref --format='%(objectname) %(refname)' refs/heads refs/tags refs/notes; }
"$bin" clone "http://127.0.0.1:$port/repo.git" "$dir/mirror" > "$dir/clone.txt"
refs "$dir/repo.git" > "$dir/clone-refs.txt"
cd "$dir/work"
at '2030-02-01T00:00:00Z'
printf 'new\n' >> a.txt && git commit -q -am more
git push -q ../repo.git main
cd - > /dev/null
git -C "$dir/repo.git" symbolic-ref HEAD refs/heads/main
git -C "$dir/repo.git" branch -D dev > /dev/null
git -C "$dir/repo.git" tag -d light > /dev/null
git -C "$dir/repo.git" tag v2 main
"$bin" fetch "http://127.0.0.1:$port/repo.git" "$dir/mirror" > "$dir/fetch.txt"
refs "$dir/repo.git" > "$dir/fetch-refs.txt"
git -C "$dir/mirror" fsck --strict --no-dangling > /dev/null
kill "$pid"; wait "$pid" 2>/dev/null || true
python3 - "$dir" "$port" <<'PY'
import sys, os, subprocess
d, port = sys.argv[1:]
print('//! Made by `gen/record.sh`: exo_fetch against `git http-backend` (git %s) behind'
      % subprocess.run(['git', 'version'], capture_output=True, text=True).stdout.split()[2])
print('//! exo_smart\'s `gen/server.py`: a clone, then a fetch after upstream changed. The')
print('//! mirror passed `git fsck --strict` after both. Hex, except where said.')
print()
print('/// The port the server listened on (in the URL and Host headers).')
print('pub const PORT: u16 = %s;' % port)
for phase in ('clone', 'fetch'):
    refs = open(os.path.join(d, phase + '-refs.txt')).read().strip().split('\n')
    print('/// The upstream\'s branches, tags and notes after the %s, as `<id> <name>` lines.' % phase)
    print('pub const %s_REFS: &str = "%s";' % (phase.upper(), '\\n'.join(refs)))
    ex = [l.split(' ')[1:] for l in open(os.path.join(d, phase + '.txt')).read().splitlines() if l.startswith('EXCHANGE ')]
    print('/// Each connection of the %s: what the client sent, and what the server answered.' % phase)
    print('pub const %s: [(&str, &str); %d] = [' % (phase.upper(), len(ex)))
    for sent, got in ex:
        print('    (\n        "%s",\n        "%s",\n    ),' % (sent, got))
    print('];')
PY
rm -rf "$dir"
