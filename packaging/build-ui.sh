#!/bin/sh
# Builds the portable exograph (rattle/rust/) with the web UI inside: installs the UI's
# locked packages, builds ui/dist twice to check that the bundle is reproducible, then
# compiles it into the binary. Arguments go to `cargo build`:
#
#   packaging/build-ui.sh --release
#   packaging/build-ui.sh --release --target x86_64-unknown-linux-musl
#
# With --release the binary is rattle/rust/target/[<target>/]release/exograph, as
# packaging/build.sh has it. It needs neither this checkout nor Node to run. Building needs
# Node 22.12 or later. Any missing piece fails the build: Node, a package, a file of ui/dist or its index.

set -eu
# With it, cd can print the directory it goes to.
unset CDPATH

root=$(cd "$(dirname "$0")/.." && pwd)

# The release workflow supplies GITHUB_SHA, as for version.sh. Without the
# revision feature the parity runner cannot identify a static Linux archive.
# A source build can supply its commit explicitly or build without Git.
features=ui
revision=${EXOGRAPH_REVISION:-${GITHUB_SHA:-}}
if [ -n "$revision" ]; then
    export EXOGRAPH_REVISION="$revision"
    features=ui,revision
fi

command -v npm >/dev/null 2>&1 || {
    echo "$0: building the web UI needs Node 22.12 or later, and npm is not on PATH" >&2
    exit 1
}
(cd "$root/ui" && npm ci && npm run check:bundle)
# Named here, so that no setting of cargo's moves the target directory. As with any cargo
# build, a target set in cargo's configuration adds its <target>/ to the path.
cargo build --locked --manifest-path "$root/rattle/rust/Cargo.toml" --package exograph --bin exograph \
    --features "$features" --target-dir "$root/rattle/rust/target" "$@"
