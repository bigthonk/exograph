#!/bin/sh
# Installs exograph from a GitHub release: macOS (Apple silicon, Intel) and Linux
# (x86_64, aarch64; static binaries that run on any distribution).
#
#   curl -fsSL https://github.com/bigthonk/exograph/releases/latest/download/install.sh | sh
#
# It downloads the archive for this machine and the release's SHA256SUMS, checks the
# archive against it, and puts the binary in ~/.local/bin. It changes no shell profile:
# when that directory is not on PATH it says what to add. Settings, all optional:
#
#   EXOGRAPH_VERSION       the release to install, such as v0.1.0 (default: the release
#                          this copy was attached to, else the latest)
#   EXOGRAPH_INSTALL_DIR   where to put the binary (default: ~/.local/bin)
#   EXOGRAPH_TARGET        the build to install, such as x86_64-unknown-linux-musl
#                          (default: this machine's)
#   EXOGRAPH_DOWNLOAD_URL  where releases are downloaded from (default:
#                          https://github.com/bigthonk/exograph/releases)
#
# Everything is inside main, which runs on the last line, so a download cut short runs
# nothing.

set -eu

REPO_URL="https://github.com/bigthonk/exograph"
# packaging/checksums.sh writes the release's tag here in the copy that
# .github/workflows/release.yml attaches to a release.
SCRIPT_VERSION="__EXOGRAPH_VERSION__"

say() {
    printf '%s\n' "$*"
}

fail() {
    printf 'exograph install: %s\n' "$*" >&2
    exit 1
}

need() {
    command -v "$1" >/dev/null 2>&1 || fail "this needs $1, which is not installed"
}

# download <url> <file>
download() {
    case "$DOWNLOADER" in
        curl) curl --proto '=https,file' --proto-redir '=https' --tlsv1.2 --retry 3 -fsSL "$1" -o "$2" ;;
        wget) wget --https-only --secure-protocol=TLSv1_2 --tries=3 -q -O "$2" "$1" ;;
    esac || fail "could not download $1"
}

# The tag of the latest published release.
latest_version() {
    case "$DOWNLOADER" in
        curl)
            # GitHub answers /releases/latest with a redirect to /releases/tag/<tag>.
            url=$(curl --proto '=https' --tlsv1.2 --retry 3 -fsSLI -o /dev/null -w '%{url_effective}' "$REPO_URL/releases/latest") ||
                fail "could not reach $REPO_URL"
            ;;
        wget)
            url=$(wget --https-only -q -O - "https://api.github.com/repos/bigthonk/exograph/releases/latest" |
                sed -n 's/.*"html_url": *"\([^"]*\/releases\/tag\/[^"]*\)".*/\1/p' | head -n 1) ||
                fail "could not reach the GitHub API"
            ;;
    esac
    case "$url" in
        */releases/tag/*) printf '%s\n' "${url##*/}" ;;
        *) fail "found no published release at $REPO_URL/releases" ;;
    esac
}

detect_target() {
    os=$(uname -s)
    arch=$(uname -m)
    case "$os" in
        Darwin)
            # A shell under Rosetta reports x86_64 on Apple silicon: install the native build.
            if [ "$arch" = x86_64 ] && [ "$(sysctl -n sysctl.proc_translated 2>/dev/null || true)" = 1 ]; then
                arch=arm64
            fi
            case "$arch" in
                arm64 | aarch64) echo aarch64-apple-darwin ;;
                x86_64) echo x86_64-apple-darwin ;;
                *) unsupported "$os" "$arch" ;;
            esac
            ;;
        Linux)
            case "$arch" in
                x86_64 | amd64) echo x86_64-unknown-linux-musl ;;
                aarch64 | arm64) echo aarch64-unknown-linux-musl ;;
                *) unsupported "$os" "$arch" ;;
            esac
            ;;
        MINGW* | MSYS* | CYGWIN* | Windows_NT)
            fail "Windows is not supported yet; exograph runs on macOS and Linux (WSL included)"
            ;;
        *) unsupported "$os" "$arch" ;;
    esac
}

unsupported() {
    fail "there is no prebuilt exograph for $1 $2. To build it from source: $REPO_URL/blob/main/docs/GUIDE.md#install"
}

# sha256 <file>: the file's SHA-256 in hex.
sha256() {
    if command -v sha256sum >/dev/null 2>&1; then
        sha256sum "$1" | cut -d ' ' -f 1
    elif command -v shasum >/dev/null 2>&1; then
        shasum -a 256 "$1" | cut -d ' ' -f 1
    else
        fail "this needs sha256sum or shasum to check the download"
    fi
}

main() {
    need uname
    need tar
    need mktemp
    if command -v curl >/dev/null 2>&1; then
        DOWNLOADER=curl
    elif command -v wget >/dev/null 2>&1; then
        DOWNLOADER=wget
    else
        fail "this needs curl or wget"
    fi

    target="${EXOGRAPH_TARGET:-}"
    [ -n "$target" ] || target=$(detect_target)

    version="${EXOGRAPH_VERSION:-}"
    if [ -z "$version" ]; then
        case "$SCRIPT_VERSION" in
            __*) version=$(latest_version) ;;
            *) version="$SCRIPT_VERSION" ;;
        esac
    fi
    case "$version" in
        v*) ;;
        *) version="v$version" ;;
    esac

    base="${EXOGRAPH_DOWNLOAD_URL:-$REPO_URL/releases}/download/$version"
    stem="exograph-$version-$target"
    tmp=$(mktemp -d)
    trap 'rm -rf "$tmp"' EXIT
    trap 'exit 1' INT TERM

    say "Installing exograph $version ($target)"
    download "$base/$stem.tar.gz" "$tmp/$stem.tar.gz"
    download "$base/SHA256SUMS" "$tmp/SHA256SUMS"
    expected=$(awk -v f="$stem.tar.gz" '$2 == f || $2 == "*" f { print $1 }' "$tmp/SHA256SUMS")
    [ -n "$expected" ] || fail "SHA256SUMS of $version has no line for $stem.tar.gz"
    actual=$(sha256 "$tmp/$stem.tar.gz")
    [ "$actual" = "$expected" ] || fail "the download does not match SHA256SUMS (got $actual, expected $expected)"

    tar -xzf "$tmp/$stem.tar.gz" -C "$tmp"
    [ -f "$tmp/$stem/exograph" ] || fail "the archive holds no $stem/exograph"

    dir="${EXOGRAPH_INSTALL_DIR:-}"
    if [ -z "$dir" ]; then
        [ -n "${HOME:-}" ] || fail "HOME is not set; set EXOGRAPH_INSTALL_DIR"
        dir="$HOME/.local/bin"
    fi
    mkdir -p "$dir" || fail "could not make $dir"
    # Copy beside the old binary, then rename over it: a running exograph keeps its file.
    cp "$tmp/$stem/exograph" "$dir/.exograph.$$" || fail "could not write to $dir"
    chmod 755 "$dir/.exograph.$$"
    mv -f "$dir/.exograph.$$" "$dir/exograph" || fail "could not write $dir/exograph"
    installed=$("$dir/exograph" --version) || fail "$dir/exograph does not run on this machine"
    say "Installed $installed at $dir/exograph"

    case ":${PATH:-}:" in
        *":$dir:"*)
            found=$(command -v exograph 2>/dev/null || true)
            if [ -n "$found" ] && [ "$found" != "$dir/exograph" ]; then
                say ""
                say "Note: $found comes first on your PATH, so \`exograph\` runs that one."
            fi
            ;;
        *)
            say ""
            say "$dir is not on your PATH. Add it, then open a new terminal:"
            case "${SHELL:-}" in
                */zsh) say "  echo 'export PATH=\"$dir:\$PATH\"' >> ~/.zshrc" ;;
                */fish) say "  fish_add_path $dir" ;;
                */bash) say "  echo 'export PATH=\"$dir:\$PATH\"' >> ~/.bashrc" ;;
                *) say "  export PATH=\"$dir:\$PATH\"" ;;
            esac
            ;;
    esac

    say ""
    if "$dir/exograph" --help 2>/dev/null | grep -Eq '^[[:space:]]*exograph demo([[:space:]]|$)'; then
        say "Try \`exograph demo\` offline first. It uses a temporary memory and registers no clients."
    fi
    say "Next: run \`exograph init\`. It makes your memory in ~/exograph and connects it to"
    say "Claude Code, Claude Desktop, Cursor and Codex, whichever are installed."
}

main "$@"
