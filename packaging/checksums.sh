#!/bin/sh
# Finishes a directory of release archives made by packaging/build.sh: writes install.sh,
# which installs that release, and SHA256SUMS over the archives and install.sh.
#
#   packaging/checksums.sh <name> <dir>
#
# Every archive in <dir> must be of release <name> and of a target that releases have, and
# there must be one.
#
# SHA256SUMS can be checked with `sha256sum -c SHA256SUMS`, or on macOS with
# `shasum -a 256 -c SHA256SUMS`.

set -eu
# With it, cd can print the directory it goes to.
unset CDPATH

[ $# -eq 2 ] || { echo "usage: $0 <name> <dir>" >&2; exit 2; }
name=$1
dir=$(cd "$2" && pwd -P)
root=$(cd "$(dirname "$0")/.." && pwd -P)
script="$root/install.sh"
"$root/packaging/version.sh" --check "$name"
# By its files and not by the path, which can differ for one directory (a bind mount).
{ [ ! -e "$dir/.git" ] && [ ! -e "$dir/packaging/checksums.sh" ]; } || {
    echo "$0: $dir is a checkout, and its install.sh is the one that is copied" >&2
    exit 1
}

if command -v sha256sum >/dev/null 2>&1; then
    sha256() { sha256sum "$@"; }
else
    sha256() { shasum -a 256 "$@"; }
fi

cd "$dir"
tmp=$(mktemp -d)
new=
trap 'rm -rf "$tmp"; [ -z "$new" ] || rm -f "$new"' EXIT
for archive in *.tar.gz; do
    case "$archive" in
        "exograph-$name-aarch64-apple-darwin.tar.gz" | "exograph-$name-x86_64-apple-darwin.tar.gz") ;;
        "exograph-$name-aarch64-unknown-linux-musl.tar.gz" | "exograph-$name-x86_64-unknown-linux-musl.tar.gz") ;;
        *) echo "$0: $dir should have only archives exograph-$name-<target>.tar.gz, not $archive" >&2; exit 1 ;;
    esac
    # What install.sh and the formula take from it, each a file with something in it.
    stem=${archive%.tar.gz}
    # gzip -t too: macOS's tar also unpacks what is not compressed at all.
    rm -rf "$tmp/one"
    mkdir "$tmp/one"
    { gzip -t "$archive" && tar -xzf "$archive" -C "$tmp/one"; } || {
        echo "$0: $archive is damaged" >&2
        exit 1
    }
    for file in exograph THIRD-PARTY-LICENSES.txt LICENSE; do
        path="$tmp/one/$stem/$file"
        { [ -f "$path" ] && [ ! -L "$path" ] && [ -s "$path" ]; } || {
            echo "$0: $archive holds no file $stem/$file" >&2
            exit 1
        }
    done
done
for file in install.sh SHA256SUMS; do
    [ ! -d "$file" ] || { echo "$0: $dir/$file is a directory" >&2; exit 1; }
done

# The name replaces the script's placeholder, which must be there once.
[ "$(grep -c '__EXOGRAPH_VERSION__' "$script")" -eq 1 ] || {
    echo "$0: install.sh should have __EXOGRAPH_VERSION__ on one line" >&2
    exit 1
}
# Each file is written beside its name and renamed: a link already there is replaced, and
# what it points to is left alone.
new=$(mktemp ./.new.XXXXXX)
sed "s/__EXOGRAPH_VERSION__/$name/" "$script" > "$new"
chmod 644 "$new"
mv -f "$new" install.sh
grep -n '^SCRIPT_VERSION=' install.sh

sha256 "exograph-$name-"*.tar.gz install.sh > "$new"
chmod 644 "$new"
mv -f "$new" SHA256SUMS
sha256 -c SHA256SUMS
cat SHA256SUMS
