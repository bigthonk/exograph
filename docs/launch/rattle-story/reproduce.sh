#!/usr/bin/env bash
# Prove the listing and two broken copies of it under the earlier contract and the
# current one. Run from the Exograph root:
#
#   bash docs/launch/rattle-story/reproduce.sh RATTLE_CHECKOUT
#
# Only a disposable worktree sees the patches. BAZEL_FLAGS adds build options, such as
# --disk_cache=DIR.
set -eu

earlier=0daa01b4b08934e288796104a1d8dc4240648cc7
current=c6a0cb7d1b5d4e003fa97a8317cde922213b3c93
rattle_rev=3237c1496bb7566637d2bacf51c67d8c984d4e56
target=//rt/crates/exo_notes_gate:exo_notes_gate_rt
goal='goal loop-i-preserved, line 480 : gate-impl-Gate-notes.loop-i'
here=$PWD/docs/launch/rattle-story
rattle=$(realpath "${1:?pass the bootstrapped Rattle checkout root}")
if [[ ! -x "$rattle/rattle/build/rattle" || $(git -C "$rattle" rev-parse HEAD) != "$rattle_rev" ]] ||
    ! git -C "$rattle" diff --quiet HEAD --; then
    echo "Setup failed. Bootstrap a clean Rattle checkout at $rattle_rev first." >&2
    exit 1
fi
read -ra flags <<<"${BAZEL_FLAGS:-}"

scratch=$(realpath "$(mktemp -d "${TMPDIR:-/tmp}/rattle-story.XXXXXX")")
tree=$scratch/exograph
cleanup() {
    if [[ -f "$tree/.git" ]]; then
        git worktree remove --force "$tree"
    fi
    # Bazel makes some output directories read-only. Don't follow symlinks.
    find "$scratch" -type d -exec chmod u+w {} +
    find "$scratch" -depth -delete
}
trap cleanup EXIT
git worktree add --quiet --detach "$tree" "$earlier"

prove() (
    cd "$tree/rattle" || exit 1
    bazel --batch --output_base="$scratch/out" build \
        --override_module="rattle=$rattle/rattle" ${flags[@]+"${flags[@]}"} "$target"
)

# check NAME EXPECTED: build what is in the worktree and compare the outcome.
check() {
    local status=0
    prove >"$scratch/build.log" 2>&1 || status=$?
    if [[ $2 == accepted && $status == 0 ]]; then
        echo "$1: accepted"
    elif [[ $2 == rejected && $status == 1 ]] && grep -qF "$goal" "$scratch/build.log"; then
        echo "$1: rejected at loop-i-preserved"
    else
        cat "$scratch/build.log" >&2
        echo "$1: expected $2, but Bazel exited $status." >&2
        exit 1
    fi
}

for contract in earlier current; do
    git -C "$tree" checkout --quiet --detach "${!contract}"
    check "$contract contract, original listing" accepted
    broken=accepted
    if [[ $contract == current ]]; then broken=rejected; fi
    for mutant in always-empty first-match-only; do
        git -C "$tree" apply "$here/$mutant.patch"
        check "$contract contract, $mutant" "$broken"
        git -C "$tree" apply -R "$here/$mutant.patch"
        git -C "$tree" diff --exit-code HEAD
    done
done
