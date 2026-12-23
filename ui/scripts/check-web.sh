#!/bin/sh
# After npm ci and Playwright's Chromium install, run the web checks on this checkout.
set -eu
unset CDPATH
cd "$(dirname "$0")/.."
export CI=true

npm run check
node --test ../site/demo/*.test.mjs

# Embed the bundle that passed the checks above. Supplying the binary keeps the
# journey setup from building the original Rust implementation instead.
root=$(cd .. && pwd)
cargo build --locked --manifest-path ../rattle/rust/Cargo.toml --package exograph \
    --bin exograph --features ui --target-dir "$root/target/portable"
export EXOGRAPH_BIN="$root/target/portable/debug/exograph"
export E2E_STRICT=1

# Even Playwright's terminal diagnostics may contain a sign-in link. Keep them
# with the private reports and print only the counts and failing source locations.
out="$root/target/ui-e2e"
mkdir -p "$out"
rm -f "$out/results.json"
echo "Running UI journeys in Chromium"
status=0
npx playwright test -c e2e/playwright.config.ts >"$out/run.log" 2>&1 || status=$?
if [ ! -s "$out/results.json" ]; then
    echo "Playwright produced no results. Check target/ui-e2e/run.log locally." >&2
    exit 1
fi
node -e '
    const { stats, suites } = require("../target/ui-e2e/results.json");
    console.log(stats);
    function summarize(suite) {
        for (const spec of suite.specs) {
            if (!spec.ok) console.error("Failed:", spec.file, "line", spec.line);
        }
        suite.suites?.forEach(summarize);
    }
    suites.forEach(summarize);
'
exit "$status"
