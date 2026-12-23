#!/bin/sh
# Builds the portable exograph (rattle/rust/) with the web UI inside: installs the UI's
# locked packages, builds ui/dist twice to check that the bundle is reproducible, then
# compiles it into the binary. Arguments go to `cargo build`:
#
#   packaging/build-ui.sh --release
#   packaging/build-ui.sh --release --target x86_64-unknown-linux-musl
#
# The binary is where cargo puts it (rattle/rust/target/[<target>/]release/exograph) and
# needs neither this checkout nor Node to run. Building needs Node 22.12 or later. Any
# missing piece fails the build: Node, a package, a file of ui/dist or its index.

set -eu

root=$(cd "$(dirname "$0")/.." && pwd)

command -v npm >/dev/null 2>&1 || {
    echo "$0: building the web UI needs Node 22.12 or later, and npm is not on PATH" >&2
    exit 1
}
(cd "$root/ui" && npm ci && npm run check:bundle)
cargo build --locked --manifest-path "$root/rattle/rust/Cargo.toml" --package exograph --bin exograph --features ui "$@"
