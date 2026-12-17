#!/usr/bin/env bash
# Audit P0, check 0.10 (first-party unsafe), finding P0-10-1 (commit 82c8c3f).
#
# `#![forbid(unsafe_code)]` is a crate-level attribute. It sits in src/lib.rs and
# src/main.rs only, and Cargo.toml has no [lints] table, so the 26 integration-test
# crates under tests/ and the library's compiled doctests are separate crates that the
# attribute does not reach. This script copies the committed tree (git archive HEAD)
# into a temporary directory and, one case at a time on a fresh copy, adds an unsafe
# block to a target and asks the compiler whether it accepts it:
#   lib            src/lib.rs, a function with an unsafe block       expect: rejected
#   lib-allow      src/lib.rs, the same under #[allow(unsafe_code)]  expect: rejected
#   lib-unittest   src/lib.rs, a #[cfg(test)] unit test              expect: rejected
#   bin            src/main.rs, a function with an unsafe block      expect: rejected
#   integration    tests/vault.rs, a test calling std::env::set_var
#                  inside an unsafe block (the 2024-edition form)     gap if accepted
#   doctest        the compiled doc example of src/access/mod.rs,
#                  the same set_var line                              gap if accepted
# Then two control cases with `[lints.rust] unsafe_code = "forbid"` added to the copy's
# Cargo.toml (design option 1): the unmodified tree must still compile for every target,
# and the integration and doctest probes are tried again.
#
# usage: 10-1.sh [<path to the exograph binary>]
#   The binary is not used: this check concerns what the compiler accepts. The argument
#   is accepted so that every P0 reproducer has the same calling convention.
#   Set CARGO_TARGET_DIR to a warm build directory to save a cold build of the
#   dependencies (several minutes); otherwise one is made inside the temporary directory.
# exit 1: the defect reproduces (some first-party target accepts an unsafe block)
# exit 0: it does not
set -u
HERE=$(cd "$(dirname "$0")" && pwd)
REPO=$(git -C "$HERE" rev-parse --show-toplevel) || exit 2
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
export CARGO_TARGET_DIR=${CARGO_TARGET_DIR:-$WORK/target}
mkdir -p "$WORK/pristine"
git -C "$REPO" archive HEAD | tar -x -C "$WORK/pristine" || exit 2
echo "tree: $(git -C "$REPO" rev-parse --short=12 HEAD)"

PROBE_FN='pub fn audit_p0_10_probe() -> u8 { let x = 1u8; unsafe { *(&raw const x) } }'
SETVAR='unsafe { std::env::set_var("AUDIT_P0_10_PROBE", "1") }'
GAPS=0
UNEXPECTED=0

fresh() { # a new copy of the committed tree; prints its path
  local d="$WORK/case-$1"
  rm -rf "$d"
  cp -R "$WORK/pristine" "$d"
  echo "$d"
}

add_lints() { printf '\n[lints.rust]\nunsafe_code = "forbid"\n' >>"$1/Cargo.toml"; }

# Insert a doctest line before the closing fence of the first doc example of
# src/access/mod.rs (that example is a compiled and run doctest).
add_doctest_probe() {
  python3 - "$1/src/access/mod.rs" "$SETVAR" <<'EOF'
import sys
path, line = sys.argv[1], sys.argv[2]
src = open(path).read().split("\n")
opened = False
for i, l in enumerate(src):
    if l.strip() == "//! ```":
        if opened:
            src.insert(i, "//! " + line + ";")
            break
        opened = True
open(path, "w").write("\n".join(src))
EOF
}

# run <case> <expect> <dir> <cargo args...>
#   expect: rejected | accepted | gap (accepted means a gap) | info (reported only)
run() {
  local name=$1 expect=$2 dir=$3
  shift 3
  local log="$WORK/$name.log"
  local sub=$1
  shift
  if (cd "$dir" && cargo "$sub" --locked "$@" >"$log" 2>&1); then
    local got=accepted
  else
    local got=rejected
  fi
  local why
  why=$(grep -m1 -E '^error(\[E[0-9]+\])?:' "$log" || true)
  printf '%-22s %-9s %s\n' "$name" "$got" "${why:-}"
  grep -E '^test src/|^test result' "$log" | sed 's/^/    /'
  case "$expect:$got" in
    rejected:rejected | accepted:accepted) ;;
    gap:accepted) GAPS=$((GAPS + 1)) ;;
    gap:rejected) ;;
    info:*) ;;
    *)
      UNEXPECTED=$((UNEXPECTED + 1))
      tail -20 "$log"
      ;;
  esac
}

d=$(fresh lib); echo "$PROBE_FN" >>"$d/src/lib.rs"
run lib rejected "$d" check --lib

d=$(fresh lib-allow); printf '#[allow(unsafe_code)]\npub mod audit_p0_10_probe { %s }\n' "$PROBE_FN" >>"$d/src/lib.rs"
run lib-allow rejected "$d" check --lib

d=$(fresh lib-unittest)
printf '#[cfg(test)]\nmod audit_p0_10_probe { #[test] fn probe() { %s; } }\n' "$SETVAR" >>"$d/src/lib.rs"
run lib-unittest rejected "$d" check --lib --profile test

d=$(fresh bin); echo "$PROBE_FN" >>"$d/src/main.rs"
run bin rejected "$d" check --bin exograph

d=$(fresh integration); printf '\n#[test]\nfn audit_p0_10_probe() { %s; }\n' "$SETVAR" >>"$d/tests/vault.rs"
run integration gap "$d" check --test vault

d=$(fresh doctest); add_doctest_probe "$d"
grep -n 'AUDIT_P0_10_PROBE' "$d/src/access/mod.rs" | sed 's/^/    probe line: src\/access\/mod.rs:/'
run doctest gap "$d" test --doc -- access

echo "-- with [lints.rust] unsafe_code = \"forbid\" in Cargo.toml (control, design option 1)"
d=$(fresh lints-clean); add_lints "$d"
run lints-clean-all accepted "$d" check --all-targets

d=$(fresh lints-integration); add_lints "$d"
printf '\n#[test]\nfn audit_p0_10_probe() { %s; }\n' "$SETVAR" >>"$d/tests/vault.rs"
run lints-integration rejected "$d" check --test vault

d=$(fresh lints-doctest); add_lints "$d"; add_doctest_probe "$d"
run lints-doctest info "$d" test --doc -- access

echo "targets that accepted an unsafe block (gaps): $GAPS; cases with an unexpected result: $UNEXPECTED"
if [ "$GAPS" -gt 0 ]; then
  echo "DEFECT REPRODUCES: a first-party crate target is not covered by forbid(unsafe_code)"
  exit 1
fi
echo "no gap: every probed target rejects unsafe code"
exit 0
