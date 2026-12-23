#!/bin/sh
# Prints the version of the rewrite of Exograph, such as 0.1.0: `version` under
# [workspace.package] in rattle/rust/Cargo.toml, the one place it is written.
#
#   packaging/version.sh          0.1.0
#   packaging/version.sh --name   the name a release's files carry. On a tag v*, the tag,
#                                 which must be v<version>; otherwise v<version>-dev.<commit>.
#                                 Read from GITHUB_REF_TYPE, GITHUB_REF_NAME and GITHUB_SHA.

set -eu

manifest="$(dirname "$0")/../rattle/rust/Cargo.toml"
version=$(awk '
    /^\[/ { inside = ($0 == "[workspace.package]") }
    inside && /^version = "/ { split($0, part, "\""); print part[2]; exit }
' "$manifest")
[ -n "$version" ] || { echo "$0: no version under [workspace.package] in $manifest" >&2; exit 1; }

case "${1:-}" in
    "") printf '%s\n' "$version" ;;
    --name)
        if [ "${GITHUB_REF_TYPE:-}" = tag ]; then
            if [ "$GITHUB_REF_NAME" != "v$version" ]; then
                echo "$0: tag $GITHUB_REF_NAME does not match version $version of $manifest" >&2
                exit 1
            fi
            printf '%s\n' "$GITHUB_REF_NAME"
        else
            commit=${GITHUB_SHA:-$(git -C "$(dirname "$0")" rev-parse HEAD)}
            printf 'v%s-dev.%.12s\n' "$version" "$commit"
        fi
        ;;
    *) echo "usage: $0 [--name]" >&2; exit 2 ;;
esac
