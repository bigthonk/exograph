#!/bin/sh
# Finishes a directory of release archives made by packaging/build.sh: writes install.sh,
# which installs that release, and SHA256SUMS over the archives and install.sh.
#
#   packaging/checksums.sh <name> <dir>
#
# Every archive in <dir> must be of release <name>, and there must be one.
#
# SHA256SUMS can be checked with `sha256sum -c SHA256SUMS`, or on macOS with
# `shasum -a 256 -c SHA256SUMS`.

set -eu

[ $# -eq 2 ] || { echo "usage: $0 <name> <dir>" >&2; exit 2; }
name=$1
dir=$2
script="$(dirname "$0")/../install.sh"

if command -v sha256sum >/dev/null 2>&1; then
    sha256() { sha256sum "$@"; }
else
    sha256() { shasum -a 256 "$@"; }
fi

# The name replaces the script's placeholder, which must be there once.
[ "$(grep -c '__EXOGRAPH_VERSION__' "$script")" -eq 1 ] || {
    echo "$0: install.sh should have __EXOGRAPH_VERSION__ on one line" >&2
    exit 1
}
sed "s/__EXOGRAPH_VERSION__/$name/" "$script" > "$dir/install.sh"
grep -n '^SCRIPT_VERSION=' "$dir/install.sh"

cd "$dir"
for archive in *.tar.gz; do
    case "$archive" in
        "exograph-$name-"*) ;;
        *) echo "$0: $dir should have only archives exograph-$name-<target>.tar.gz, not $archive" >&2; exit 1 ;;
    esac
done
sha256 "exograph-$name-"*.tar.gz install.sh > SHA256SUMS
sha256 -c SHA256SUMS
cat SHA256SUMS
