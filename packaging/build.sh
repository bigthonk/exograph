#!/bin/sh
# Builds exograph from the Cargo workspace in rattle/rust/ for one target, with the web UI
# inside (packaging/build-ui.sh, which needs Node), and packs it as
# <out>/exograph-<name>-<target>.tar.gz. .github/workflows/release.yml does that for each
# target of a release.
#
#   packaging/build.sh <target> <name> <out>
#   packaging/build.sh x86_64-unknown-linux-musl "$(packaging/version.sh --name)" dist
#
# The machine must be able to run the target's programs: the binary is started and has to
# report the version of packaging/version.sh. A musl binary, as releases have for Linux,
# has to be static, so that it runs on any distribution.

set -eu
# With it, cd can print the directory it goes to.
unset CDPATH

[ $# -eq 3 ] || { echo "usage: $0 <target> <name> <out>" >&2; exit 2; }
target=$1
name=$2
mkdir -p "$3"
out=$(cd "$3" && pwd)
root=$(cd "$(dirname "$0")/.." && pwd)

fail() {
    echo "$0: $*" >&2
    exit 1
}

"$root/packaging/version.sh" --check "$name"
# The binary carries its commit, by which docs/ui/PARITY.md's runner knows a release build:
# the same one that version.sh names a build after.
EXOGRAPH_REVISION=${EXOGRAPH_REVISION:-${GITHUB_SHA:-$(git -C "$root" rev-parse HEAD)}}
export EXOGRAPH_REVISION
"$root/packaging/build-ui.sh" --release --target "$target"
build="$root/rattle/rust/target"
bin="$build/$target/release/exograph"

file "$bin"
case "$target" in
    *-musl) file "$bin" | grep -Eq 'statically linked|static-pie linked' || fail "$bin is not statically linked" ;;
esac
grep -aqF "exograph-revision=$EXOGRAPH_REVISION;" "$bin" || fail "$bin does not carry the commit $EXOGRAPH_REVISION"
reported=$("$bin" --version) || fail "$bin does not start"
version=$("$root/packaging/version.sh")
[ "$reported" = "exograph $version" ] || fail "$bin reports \"$reported\", not \"exograph $version\""

stem="exograph-$name-$target"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
mkdir "$tmp/$stem"
cp "$bin" "$root/LICENSE" "$root/README.md" "$tmp/$stem/"
licences="$tmp/$stem/THIRD-PARTY-LICENSES.txt"
python3 "$root/packaging/third_party_licenses.py" --target "$target" \
    --manifest-path "$root/rattle/rust/crates/exograph/Cargo.toml" --out "$licences"
# The npm packages in the web UI. The program serves the same text at /licenses.txt.
[ -s "$root/ui/dist/licenses.txt" ] || fail "the UI's build left no ui/dist/licenses.txt"
{
    printf '\n%s\n' "=============================================================================="
    cat "$root/ui/dist/licenses.txt"
} >> "$licences"
case "$target" in
    *-musl)
        # The binary holds a copy of musl, whose MIT licence asks for its notice in copies.
        # EXOGRAPH_MUSL_NOTICE names the file, by default the one of Debian's package musl.
        notice="${EXOGRAPH_MUSL_NOTICE:-/usr/share/doc/musl/copyright}"
        { grep -q "Permission is hereby granted" "$notice" && grep -q "Rich Felker" "$notice"; } ||
            fail "no musl licence at $notice (apt-get install musl, or set EXOGRAPH_MUSL_NOTICE)"
        {
            printf '\n%s\n' "=============================================================================="
            printf '%s\n\n' "musl libc, statically linked into this build (https://musl.libc.org):"
            cat "$notice"
        } >> "$licences"
        ;;
esac

# COPYFILE_DISABLE stops macOS tar from adding ._ metadata files.
# Written under another name in the same directory, so the rename leaves no half archive.
part=$(mktemp "$out/.part.XXXXXX")
trap 'rm -rf "$tmp"; rm -f "$part"' EXIT
COPYFILE_DISABLE=1 tar -C "$tmp" -czf "$part" "$stem"
chmod 644 "$part"
[ ! -d "$out/$stem.tar.gz" ] || fail "$out/$stem.tar.gz is a directory"
mv -f "$part" "$out/$stem.tar.gz"
tar -tzvf "$out/$stem.tar.gz"
