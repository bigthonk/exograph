#!/bin/sh
# After npm ci and Playwright's Chromium install, run the web checks on this checkout.
#
#   check-web.sh                             everything
#   check-web.sh checks                      everything but the browser journeys
#   check-web.sh journeys [argument ...]     the journeys, with these arguments for Playwright,
#                                            such as --project=local --shard=1/2 (no --reporter:
#                                            the results are read from the configured one)
#
# CI runs the parts side by side (.github/workflows/web.yml).
set -eu
usage() {
    echo "usage: check-web.sh [checks | journeys [playwright argument ...]]" >&2
    exit 2
}
part=all
if [ "$#" -gt 0 ]; then
    part=$1
    shift
    case "$part" in
        checks) [ "$#" -eq 0 ] || usage ;;
        journeys)
            for argument in "$@"; do
                case "$argument" in --reporter | --reporter=*) usage ;; esac
            done
            ;;
        *) usage ;;
    esac
fi
unset CDPATH
cd "$(dirname "$0")/.."
export CI=true

if [ "$part" = journeys ]; then
    # Here too, so that CI notices when the part that runs all the tests is gone.
    npx vitest run scripts/check-web.test.mjs
    npm run build
else
    node --test ../scripts/discovery/*.test.mjs
    npm run check
    node --test ../site/*/*.test.mjs ../site/design/tests/*.test.mjs
fi

# Embed the bundle once, and test the same executable over HTTP and in the browser.
root=$(cd .. && pwd)
host=$(rustc --print host-tuple)
# The journeys time the page beside this server, and the budgets are those of a production
# build (docs/ui/DESIGN.md, section 12). Unoptimised, it takes three times as long to answer,
# on the cores the browser needs to paint. The dev profile's checks stay on.
export CARGO_PROFILE_DEV_OPT_LEVEL="${CARGO_PROFILE_DEV_OPT_LEVEL:-1}"
cargo build --locked --manifest-path ../Cargo.toml --package exograph \
    --bin exograph --features ui --target "$host" --target-dir "$root/target/portable"
export EXOGRAPH_BIN="$root/target/portable/$host/debug/exograph"
if [ ! -x "$EXOGRAPH_BIN" ]; then
    echo "Cargo did not produce an executable for the browser journeys." >&2
    exit 1
fi
if [ "$part" != journeys ]; then
    EXOGRAPH_UI_TEST_BIN="$EXOGRAPH_BIN" cargo test --locked --manifest-path ../tests/ui/Cargo.toml
    # With the binary, this also compares the answers printed in the agents' guide.
    node --test ../site/agents/guide.test.mjs
fi
[ "$part" != checks ] || exit 0
export E2E_STRICT=1

# Even Playwright's terminal diagnostics may contain a sign-in link. Keep them
# with the private reports and print only counts, source locations and validated Atlas measurements.
out="$root/target/ui-e2e"
mkdir -p "$out"
rm -f "$out/results.json"
echo "Running UI journeys in Chromium"
status=0
npx playwright test -c e2e/playwright.config.ts "$@" >"$out/run.log" 2>&1 || status=$?
node scripts/report-journeys.mjs "$status"
