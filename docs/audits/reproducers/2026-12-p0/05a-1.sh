#!/usr/bin/env bash
# Audit P0, check 0.5 run A, finding P0-05a-1 (supporting reproducer), commit 82c8c3f.
#
# The write log is appended in place, not written through a temporary file. This
# script cuts one append short with a file size limit (the same short write a full
# disk gives) and shows what is left: the start of a log line with no line end, in
# the file the contract calls the truth and never rewrites.
#
# The second half of the finding (the next write of the same session puts its line
# straight after that fragment, and the joined line is not JSON) is the ignored test
# finding_1_... in tests/audit_p0_05a.rs: a file size limit cannot show it, because
# a file at its limit takes no further append.
#
#   usage: 05a-1.sh <path to the exograph binary>
#   exit 1: the defect reproduces (a cut-short line is left in the log)
#   exit 0: it does not
set -u
bin=${1:?usage: 05a-1.sh <path to the exograph binary>}
case "$bin" in /*) ;; *) bin="$PWD/$bin" ;; esac
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
cd "$work" || exit 2
mkdir root
printf 'schema = 2\norganisation = "larkspur"\n\n[people.alice]\n' > root/exograph.toml
vault=root/vaults/person/alice

# 1. An ordinary write, with no limit: it creates the vault and one whole log line.
"$bin" call --root "$work/root" --as person:alice note_append \
  '{"note":"a.md","title":"A","observations":[{"category":"fact","text":"one","provenance":"stated","unsourced":"the audit"}]}' \
  > first.json 2> first.err || { echo "setup failed:"; cat first.err; exit 2; }

# 2. A write whose log line is about 17,000 bytes, under a limit of 8 blocks per file
#    (4,096 or 8,192 bytes, by the shell). SIGXFSZ is ignored, as a server under a
#    process manager may have it, so the write call returns "file too large".
args=$(python3 -c '
import json
obs = [{"category": "fact", "text": ("word%02d " % i) * 240, "provenance": "stated", "unsourced": "the audit"} for i in range(10)]
print(json.dumps({"note": "big.md", "title": "Big", "observations": obs}))')
(
  trap '' XFSZ
  ulimit -f 8
  "$bin" call --root "$work/root" --as person:alice note_append "$args" > second.json 2> second.err
  echo "exit status of the limited call: $?"
)
echo "its answer: $(tr -d '\n' < second.json | sed "s#$work#.#g" | cut -c1-240)"

# 3. What is on disk.
echo "big.md exists: $([ -e "$vault/big.md" ] && echo yes || echo no)"
found=0
for f in "$vault"/.exograph/writes/*/*.jsonl; do
  bytes=$(wc -c < "$f" | tr -d ' ')
  ends=$(tail -c 1 "$f" | od -An -tx1 | tr -d ' \n')
  lines=$(grep -c '' "$f")
  whole=$(python3 -c '
import json, sys
n = 0
for line in open(sys.argv[1], "rb").read().split(b"\n"):
    if line:
        try:
            json.loads(line); n += 1
        except ValueError:
            pass
print(n)' "$f")
  echo "log file ${f#"$work"/}: $bytes bytes, last byte 0x$ends, $whole whole JSON line(s) of $lines"
  if [ "$bytes" -gt 0 ] && [ "$ends" != "0a" ]; then
    found=1
  fi
done
if [ "$found" = 1 ]; then
  echo "REPRODUCED: a failed append left the start of a line, with no line end, in the write log"
  exit 1
fi
echo "not reproduced: every log file ends with a line end"
exit 0
