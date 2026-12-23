#!/bin/sh
# Installs a built release on this machine with Homebrew, from the formula that
# packaging/homebrew/formula.sh writes for it, runs the formula's own test, and takes it
# off again.
#
#   packaging/homebrew/test.sh <name> <dir>
#
# <dir> has the four archives and SHA256SUMS. The formula goes in a new tap of its own,
# exograph-test/run-<process id>, and downloads from <dir>. Only what this run made is
# taken off again. It refuses to run where Homebrew already has an exograph.

set -eu
# With it, cd can print the directory it goes to.
unset CDPATH

[ $# -eq 2 ] || { echo "usage: $0 <name> <dir>" >&2; exit 2; }
name=$1
dir=$(cd "$2" && pwd)
here=$(cd "$(dirname "$0")" && pwd)
tap="exograph-test/run-$$"
version=$("$here/../version.sh")
"$here/../version.sh" --check "$name"

export HOMEBREW_NO_AUTO_UPDATE=1 HOMEBREW_NO_AUTOREMOVE=1 HOMEBREW_NO_INSTALL_CLEANUP=1 HOMEBREW_NO_ANALYTICS=1
have=$(brew list --formula)
if printf '%s\n' "$have" | grep -qx exograph; then
    echo "$0: exograph is already installed with Homebrew" >&2
    exit 1
fi

if [ -e "$(brew --repository "$tap")" ]; then
    echo "$0: there is already a tap $tap" >&2
    exit 1
fi

tmp=$(mktemp -d)
tapped=
cleanup() {
    status=$?
    trap - EXIT
    # Homebrew knows which tap an exograph is from: one that is only half installed is
    # taken off, and another run's is left.
    if [ -n "$tapped" ]; then
        have=$(brew list --formula --full-name) || status=1
        if printf '%s\n' "$have" | grep -qx "$tap/exograph"; then
            brew uninstall --force "$tap/exograph" || status=1
        fi
        brew untap --force "$tap" || status=1
    fi
    rm -rf "$tmp"
    exit "$status"
}
trap cleanup EXIT
trap 'exit 1' INT TERM

# As GitHub serves a release: <base>/download/<name>/<file>.
mkdir -p "$tmp/download"
ln -s "$dir" "$tmp/download/$name"

brew tap-new --no-git "$tap"
tapped=yes
formula="$(brew --repository "$tap")/Formula/exograph.rb"
url=$(python3 -c 'import pathlib, sys; print(pathlib.Path(sys.argv[1]).resolve().as_uri())' "$tmp")
EXOGRAPH_DOWNLOAD_URL="$url" "$here/formula.sh" "$name" "$dir/SHA256SUMS" "$version" > "$formula"
brew install --formula "$tap/exograph"
brew test --verbose "$tap/exograph"

bin="$(brew --prefix "$tap/exograph")/bin/exograph"
reported=$("$bin" --version)
[ "$reported" = "exograph $version" ] || {
    echo "$0: $bin reports \"$reported\", not \"exograph $version\"" >&2
    exit 1
}
echo "Homebrew installed $reported"
