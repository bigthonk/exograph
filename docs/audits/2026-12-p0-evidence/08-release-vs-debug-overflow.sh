#!/bin/bash
# Audit P0, check 0.8, commit 82c8c3f: evidence for the release-profile question, not a
# finding of its own (the defect is P0-07ta-1). Usage: 08-release-vs-debug-overflow.sh
# <exograph binary>. It builds a root with one four-commit repository in a mktemp -d
# directory, asks `exograph call history` for the first page of `log`, sets the
# unsigned cursor's offset to u64::MAX and asks for the next page. A debug build
# (overflow checks on) panics inside the tool and answers `internal`; a release build
# (no [profile.release], so overflow checks off) wraps the offset to 0 and answers as
# if nothing happened. Prints the exit status, stdout and stderr.
set -u
B=$1
W=$(mktemp -d)
export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1
git init -q -b main "$W/up"
for i in 0 1 2 3; do
  printf 'pub fn price() -> u32 { %s }\n' $i > "$W/up/price.rs"
  git -C "$W/up" add -A
  git -C "$W/up" -c user.name=A -c user.email=a@example.test commit -q -m "c$i"
done
mkdir -p "$W/root/vaults/org"
printf 'schema = 2\norganisation = "alex"\n\n[people.alex]\n\n[[repo]]\nurl = "%s"\nid = "example.test/acme/up"\nrefs = ["HEAD"]\n' "$W/up" > "$W/root/exograph.toml"
"$B" sync --root "$W/root" > /dev/null 2>&1
FIRST=$("$B" call --root "$W/root" history '{"op":"log","repo":["example.test/acme/up"],"limit":1}')
ARGS=$(printf '%s' "$FIRST" | python3 -I -c '
import sys, json, base64
first = json.load(sys.stdin)
c = first["cursor"]
wire = json.loads(base64.urlsafe_b64decode(c + "=" * (-len(c) % 4)))
wire["o"] = 2**64 - 1
cur = base64.urlsafe_b64encode(json.dumps(wire, separators=(",", ":")).encode()).decode().rstrip("=")
print(json.dumps({"op": "log", "repo": ["example.test/acme/up"], "limit": 1, "cursor": cur}))')
OUT=$("$B" call --root "$W/root" history "$ARGS" 2>"$W/err"); CODE=$?
echo "exit: $CODE"
echo "stdout: $OUT" | python3 -I -c 'import sys; t=sys.stdin.read(); print(t[:600])'
echo "stderr: $(cat "$W/err")"
rm -rf "$W"
