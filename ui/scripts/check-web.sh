#!/bin/sh
# After npm ci and Playwright's Chromium install, run the web checks on this checkout.
set -eu
unset CDPATH
cd "$(dirname "$0")/.."
export CI=true

node --test ../scripts/discovery/*.test.mjs
npm run check
node --test ../site/*/*.test.mjs ../site/design/tests/*.test.mjs

# Embed the bundle that passed the checks above. Supplying the binary keeps the
# journey setup from building the original Rust implementation instead.
root=$(cd .. && pwd)
host=$(rustc --print host-tuple)
# The journeys time the page beside this server, and the budgets are those of a production
# build (docs/ui/DESIGN.md, section 12). Unoptimised, it takes three times as long to answer,
# on the cores the browser needs to paint. The dev profile's checks stay on.
export CARGO_PROFILE_DEV_OPT_LEVEL="${CARGO_PROFILE_DEV_OPT_LEVEL:-1}"
cargo build --locked --manifest-path ../rattle/rust/Cargo.toml --package exograph \
    --bin exograph --features ui --target "$host" --target-dir "$root/target/portable"
export EXOGRAPH_BIN="$root/target/portable/$host/debug/exograph"
if [ ! -x "$EXOGRAPH_BIN" ]; then
    echo "Cargo did not produce an executable for the browser journeys." >&2
    exit 1
fi
# With the binary, this also compares the answers printed in the agents' guide.
node --test ../site/agents/guide.test.mjs
export E2E_STRICT=1

# Even Playwright's terminal diagnostics may contain a sign-in link. Keep them
# with the private reports and print only counts, source locations and validated Atlas measurements.
out="$root/target/ui-e2e"
mkdir -p "$out"
rm -f "$out/results.json"
echo "Running UI journeys in Chromium"
status=0
npx playwright test -c e2e/playwright.config.ts >"$out/run.log" 2>&1 || status=$?
node scripts/report-journeys.mjs "$status"
