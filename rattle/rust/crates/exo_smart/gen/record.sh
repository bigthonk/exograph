#!/bin/bash
# Records a session of exo_smart (examples/record.rs) against `git http-backend` behind
# gen/server.py, on a small repository made with fixed names and dates, and writes
# src/tests/vectors.rs. Run from the crate directory, inside the rattle/rust/ cargo workspace:
#   bash gen/record.sh > src/tests/vectors.rs
# Needs git and python3. Stops only the server it started.
set -euo pipefail
dir=$(mktemp -d)
export GIT_AUTHOR_NAME=Test GIT_AUTHOR_EMAIL=test@example.test GIT_COMMITTER_NAME=Test \
  GIT_COMMITTER_EMAIL=test@example.test GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1
at() { export GIT_AUTHOR_DATE="$1" GIT_COMMITTER_DATE="$1"; }
git init -q -b main "$dir/work"
cd "$dir/work"
at '2030-01-01T00:00:00Z'
printf 'one\n' > a.txt && git add a.txt && git commit -q -m one
git branch old
git tag -a v1 -m 'version one'
at '2030-01-02T00:00:00Z'
printf 'one\ntwo\n' > a.txt && printf 'b\n' > b.txt && git add a.txt b.txt && git commit -q -m two
git notes add -m 'a note' HEAD
have=$(git rev-parse old)
cd - > /dev/null
git clone -q --bare "$dir/work" "$dir/repo.git"
git -C "$dir/repo.git" fetch -q "$dir/work" 'refs/notes/*:refs/notes/*'
cargo build -q --example record
bin=$(cargo metadata --format-version 1 --no-deps | python3 -c 'import json,sys; print(json.load(sys.stdin)["target_directory"])')/debug/examples/record
port=$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1])')
python3 gen/server.py "$port" "$dir" > "$dir/server.log" 2>&1 &
pid=$!
for _ in $(seq 1 50); do (echo > /dev/tcp/127.0.0.1/$port) 2>/dev/null && break; sleep 0.1; done
"$bin" "http://127.0.0.1:$port/old.git" "$have" > "$dir/session.txt"
kill "$pid"; wait "$pid" 2>/dev/null || true
python3 - "$dir/session.txt" "$port" "$have" <<'PY'
import sys, subprocess
lines = open(sys.argv[1]).read().splitlines()
print('//! Made by `gen/record.sh`: exo_smart against `git http-backend` (git %s) behind'
      % subprocess.run(['git', 'version'], capture_output=True, text=True).stdout.split()[2])
print('//! `gen/server.py`. Hex, except where said.')
print()
print('/// The port the server listened on (in the URLs and Host headers).')
print('pub const PORT: u16 = %s;' % sys.argv[2])
print('/// The tip of `old` (the first commit), sent as a have in the second fetch.')
print('pub const HAVE: &str = "%s";' % sys.argv[3])
refs = [l.split(' ', 1)[1] for l in lines if l.startswith('REF ')]
print('/// The refs listed, one per line: name, id, symref target, peeled id (`-` for none).')
print('pub const REFS: &str = "%s";' % '\\n'.join(refs))
for l in lines:
    if l.startswith('PACK '):
        print('/// The pack of everything the refs reach.')
        print('pub const PACK: &str = "%s";' % l.split(' ', 1)[1])
    if l.startswith('THIN '):
        print('/// The pack of what main has and `HAVE` does not.')
        print('pub const THIN: &str = "%s";' % l.split(' ', 1)[1])
ex = [l.split(' ')[1:] for l in lines if l.startswith('EXCHANGE ')]
print('/// Each connection: what the client sent, and what the server answered. The redirect,')
print('/// the advertisement (Content-Length), ls-refs (chunked), fetch, fetch with a have (both')
print('/// ended by closing).')
print('pub const EXCHANGES: [(&str, &str); %d] = [' % len(ex))
for sent, got in ex:
    print('    (\n        "%s",\n        "%s",\n    ),' % (sent, got))
print('];')
PY
rm -rf "$dir"
