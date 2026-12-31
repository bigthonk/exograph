#!/usr/bin/env bash
# Run from the Exograph root. Only the disposable worktree sees the patch.
set -eu

base=503fe14b301b7fe91df2e027bd8007d42bdcda8f
rattle_rev=3237c1496bb7566637d2bacf51c67d8c984d4e56
rattle=$(realpath "${1:?pass the bootstrapped Rattle checkout root}")
patch=$PWD/rattle/examples/graph-proof/reject-seven.patch
if [[ ! -x "$rattle/rattle/build/rattle" || $(git -C "$rattle" rev-parse HEAD) != "$rattle_rev" ]] ||
    ! git -C "$rattle" diff --quiet HEAD --; then
    echo "Setup failed. Bootstrap a clean Rattle checkout at $rattle_rev first." >&2
    exit 1
fi

scratch=$(mktemp -d)
scratch=$(realpath "$scratch")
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
git worktree add --detach "$tree" "$base"

prove() (
    cd "$tree/rattle" || exit 1
    bazel --batch --output_base="$scratch/out" build \
        --override_module="rattle=$rattle/rattle" //rattle/crates/exo_graph:exo_graph_rt
)

echo '1. Prove the clean decoder'
prove
echo '2. Reject seven edges and check the failed obligation'
git -C "$tree" apply --check "$patch"
git -C "$tree" apply "$patch"
status=0
prove >"$scratch/build.log" 2>&1 || status=$?
if (( status == 0 )); then
    echo 'Unexpected success with the patch applied.' >&2
    exit 1
fi
if (( status != 1 )) ||
    ! grep -m1 -oF 'goal returns-then-n_edges-eq7-clause-complete, line 395 :' "$scratch/build.log"; then
    cat "$scratch/build.log" >&2
    echo "Could not confirm the seven-edge proof failure (Bazel exit $status)." >&2
    exit 1
fi

echo '3. Reverse the patch and prove the clean decoder again'
git -C "$tree" apply -R "$patch"
git -C "$tree" diff --exit-code HEAD
prove
trap - EXIT
cleanup
echo 'Reproduced the seven-edge proof failure and verified recovery.'
