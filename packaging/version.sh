#!/bin/sh
# Prints the version of the rewrite of Exograph, such as 0.1.0: `version` under
# [workspace.package] in Cargo.toml, the one place it is written.
#
#   packaging/version.sh          0.1.0
#   packaging/version.sh --name   the name a release's files carry. On a tag v*, the tag,
#                                 which must be v<version>; otherwise v<version>-dev.<commit>.
#                                 Read from GITHUB_REF_TYPE, GITHUB_REF_NAME and GITHUB_SHA.
#   packaging/version.sh --check <name>
#                                 fails when <name> is neither v<version> nor
#                                 v<version>-dev.<12 digits of a commit>

set -eu
# With it, cd can print the directory it goes to.
unset CDPATH

manifest="$(dirname "$0")/../Cargo.toml"
version=$(awk '
    /^\[/ { inside = ($0 == "[workspace.package]") }
    inside && /^version = "/ { split($0, part, "\""); print part[2]; exit }
' "$manifest")
[ -n "$version" ] || { echo "$0: no version under [workspace.package] in $manifest" >&2; exit 1; }

case "${1:-}" in
    "") printf '%s\n' "$version" ;;
    --name)
        # Manual release rehearsals can produce the exact filenames needed by
        # the draft. A tag must always pass the version check below.
        if [ "${GITHUB_REF_TYPE:-}" != tag ] && [ "${EXOGRAPH_DRAFT_ASSETS:-}" = true ]; then
            printf 'v%s\n' "$version"
            exit 0
        fi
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
    --check)
        [ $# -eq 2 ] || { echo "usage: $0 --check <name>" >&2; exit 2; }
        [ "$2" = "v$version" ] && exit 0
        commit=${2#"v$version-dev."}
        ok=yes
        [ "$commit" != "$2" ] && [ ${#commit} -eq 12 ] || ok=
        case "$commit" in *[!0123456789abcdef]*) ok= ;; esac
        if [ -z "$ok" ]; then
            echo "$0: $2 is not a name for a build of version $version" >&2
            exit 1
        fi
        ;;
    *) echo "usage: $0 [--name | --check <name>]" >&2; exit 2 ;;
esac
