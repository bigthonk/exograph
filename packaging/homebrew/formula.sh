#!/bin/sh
# Prints the Homebrew formula for one release of exograph, from the release's SHA256SUMS.
#
#   packaging/homebrew/formula.sh v0.1.0 SHA256SUMS > Formula/exograph.rb
#
# The formula installs the prebuilt archives of .github/workflows/release.yml, so
# `brew install` downloads one binary and builds nothing. .github/workflows/publish.yml
# runs this when a release is published and pushes the result to the tap,
# bigthonk/homebrew-tap, where `brew install bigthonk/tap/exograph` finds it.
# EXOGRAPH_DOWNLOAD_URL replaces https://github.com/bigthonk/exograph/releases, as in
# install.sh: packaging/homebrew/test.sh installs a release that is not published yet.

set -eu

[ $# -eq 2 ] || { echo "usage: $0 <tag> <SHA256SUMS>" >&2; exit 2; }
tag=$1
sums=$2
case "$tag" in
    v[0-9]*) ;;
    *) echo "$0: the tag must look like v0.1.0, not $tag" >&2; exit 2 ;;
esac
# A build that is not of a tag is named v<version>-dev.<12 digits of the commit>
# (packaging/version.sh). A tag such as v0.2.0-dev.1 is a version of its own.
version=$(printf '%s\n' "${tag#v}" | sed 's/-dev\.[0-9a-f]\{12\}$//')
base="${EXOGRAPH_DOWNLOAD_URL:-https://github.com/bigthonk/exograph/releases}/download/$tag"

# sha <target>: the checksum of that target's archive.
sha() {
    file="exograph-$tag-$1.tar.gz"
    sum=$(awk -v f="$file" '$2 == f || $2 == "*" f { print $1 }' "$sums")
    case "$sum" in
        [0-9a-f]*) [ ${#sum} -eq 64 ] && { echo "$sum"; return; } ;;
    esac
    echo "$0: $sums has no SHA-256 for $file" >&2
    exit 1
}

mac_arm=$(sha aarch64-apple-darwin)
mac_intel=$(sha x86_64-apple-darwin)
linux_arm=$(sha aarch64-unknown-linux-musl)
linux_intel=$(sha x86_64-unknown-linux-musl)

cat <<FORMULA
# Written by packaging/homebrew/formula.sh in bigthonk/exograph for $tag. Edits here
# are replaced at the next release.
class Exograph < Formula
  desc "Memory server for AI assistants: Markdown notes in git, served over MCP"
  homepage "https://github.com/bigthonk/exograph"
  version "$version"
  license "Apache-2.0"

  on_macos do
    on_arm do
      url "$base/exograph-$tag-aarch64-apple-darwin.tar.gz"
      sha256 "$mac_arm"
    end
    on_intel do
      url "$base/exograph-$tag-x86_64-apple-darwin.tar.gz"
      sha256 "$mac_intel"
    end
  end

  on_linux do
    on_arm do
      url "$base/exograph-$tag-aarch64-unknown-linux-musl.tar.gz"
      sha256 "$linux_arm"
    end
    on_intel do
      url "$base/exograph-$tag-x86_64-unknown-linux-musl.tar.gz"
      sha256 "$linux_intel"
    end
  end

  # exograph runs git, which every Homebrew install already has: Homebrew needs it.

  def install
    bin.install "exograph"
    prefix.install "THIRD-PARTY-LICENSES.txt"
  end

  def caveats
    <<~EOS
      Run \`exograph init\` to make your memory in ~/exograph and connect it to
      Claude Code, Claude Desktop, Cursor and Codex, whichever are installed.
    EOS
  end

  test do
    assert_match version.to_s, shell_output("#{bin}/exograph --version")
    system bin/"exograph", "init", "--root", testpath/"root", "--name", "brew", "--no-clients"
    assert_path_exists testpath/"root/exograph.toml"
  end
end
FORMULA
