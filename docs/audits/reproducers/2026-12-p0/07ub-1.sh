#!/usr/bin/env bash
# Audit P0 finding P0-07ub-1 (commit 82c8c3f): `exograph credential issue --expires`
# panics when the duration ends in a multi-byte character, because parse_duration
# (src/access/credential.rs:531) splits the text at its last byte with str::split_at.
# Usage: 07ub-1.sh <path to the exograph binary>
# Exits 1 when the defect reproduces (the command panics), 0 when it does not.
set -u
bin="${1:?usage: $0 <exograph binary>}"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
mkdir -p "$work/root/vaults/org"
printf 'schema = 2\norganisation = "acme"\n\n[people.alex]\n' > "$work/root/exograph.toml"
"$bin" credential issue --root "$work/root" --as person:alex --expires "1é" >"$work/out" 2>"$work/err"
status=$?
echo "exit status: $status"
echo "stderr: $(cat "$work/err")"
if [ "$status" -eq 101 ] || grep -q "panicked" "$work/err"; then
  echo "REPRODUCED: the command panicked instead of refusing the duration"
  exit 1
fi
echo "not reproduced: the duration was refused without a panic"
exit 0
