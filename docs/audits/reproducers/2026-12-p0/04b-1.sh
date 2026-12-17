#!/usr/bin/env bash
# Audit P0, check 0.4 run B, finding P0-04b-1, on commit 82c8c3f.
#
# A holder of any valid credential asks POST /credential/exchange for three agent
# names it may not use: another person's agent, an agent whose owner left, and a name
# the config does not hold. The three refusals should read the same once the name
# asked for is taken out, and should not name an owner. On this commit they differ,
# and the first names the owner of the agent.
#
# Usage: 04b-1.sh <path to the exograph binary>
# Exits 1 when the defect reproduces, 0 when it does not, 2 on a setup failure.
set -u
BIN=${1:?usage: 04b-1.sh <exograph binary>}
WORK=$(mktemp -d)
SERVER=
cleanup() {
  if [ -n "$SERVER" ]; then kill "$SERVER" 2>/dev/null; wait "$SERVER" 2>/dev/null; fi
  rm -rf "$WORK"
}
trap cleanup EXIT

ROOT=$WORK/root
mkdir -p "$ROOT/vaults/org" "$ROOT/vaults/person/alex" "$ROOT/vaults/person/bea"
cat > "$ROOT/exograph.toml" <<'EOF'
schema = 2
organisation = "acme"

[people.alex]
teams = ["red"]

[people.bea]
teams = ["blue"]

[agents.alex-bot]
owner = "person:alex"

[agents.bea-bot]
owner = "person:bea"

[agents.orphan-bot]
owner = "person:gone"
EOF
for v in org person/alex person/bea; do
  git -C "$ROOT/vaults/$v" init -q
done

ISSUED=$("$BIN" credential issue --root "$ROOT" --as person:bea) || { echo "setup: issue failed"; exit 2; }
TOKEN=$(printf '%s' "$ISSUED" | sed -n 's/.*"token": *"\([^"]*\)".*/\1/p')
[ -n "$TOKEN" ] || { echo "setup: no token in: (credential output withheld)"; exit 2; }

"$BIN" serve --root "$ROOT" --http 127.0.0.1:0 2> "$WORK/stderr" &
SERVER=$!
ADDR=
for _ in $(seq 1 300); do
  ADDR=$(sed -n 's#.*over HTTP at http://\([^/]*\)/mcp.*#\1#p' "$WORK/stderr" | head -1)
  [ -n "$ADDR" ] && break
  sleep 0.1
done
[ -n "$ADDR" ] || { echo "setup: the server did not say where it listens"; cat "$WORK/stderr"; exit 2; }

declare -a SEEN
reproduced=0
for agent in alex-bot orphan-bot ghost; do
  out=$(curl -s -o "$WORK/body" -w '%{http_code}' -X POST "http://$ADDR/credential/exchange" \
    -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
    --data "{\"agent\": \"$agent\"}")
  body=$(cat "$WORK/body")
  echo "exchange {\"agent\": \"$agent\"} as person:bea -> $out $body"
  case "$body" in
    *person:alex*|*person:gone*) echo "  the refusal names the owner of $agent"; reproduced=1 ;;
  esac
  SEEN+=("$out ${body//$agent/<name>}")
done
if [ "${SEEN[0]}" != "${SEEN[1]}" ] || [ "${SEEN[1]}" != "${SEEN[2]}" ]; then
  echo "the three refusals differ once the name asked for is taken out"
  reproduced=1
fi
if [ "$reproduced" = 1 ]; then
  echo "REPRODUCED: P0-04b-1"
  exit 1
fi
echo "not reproduced: the three refusals are one answer and name no owner"
exit 0
