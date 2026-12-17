#!/usr/bin/env bash
# The mechanical checks of tier P0 of docs/audits/rust-audit-spec.md.
#
#   docs/audits/run-p0.sh <output directory>
#
# Run it from the repository root, on the commit to audit. It changes nothing in the
# repository: every command reads, and every result is written under the output
# directory, which must be OUTSIDE the repository (the history scans can print secrets).
# It answers "what do the tools say", not "does the check pass": a person or an agent
# classifies each hit afterwards (docs/audits/README.md).
#
# Build artifacts go where CARGO_TARGET_DIR says; set it if the repository's own target/
# must not be touched.
#
# Tools: cargo with clippy, git, python3. Optional, reported as MISSING when absent:
# cargo-deny, cargo-audit (cargo install --locked), gitleaks, trufflehog.
set -u
OUT="${1:?usage: docs/audits/run-p0.sh <output directory outside the repository>}"
ROOT="$(git rev-parse --show-toplevel)" || exit 2
cd "$ROOT" || exit 2
mkdir -p "$OUT" || exit 2
OUT="$(cd "$OUT" && pwd)"
case "$OUT/" in "$ROOT"/*) echo "the output directory must be outside the repository" >&2; exit 2;; esac
HITS="$ROOT/docs/audits/tools/clippy_hits.py"
COUNTS="$OUT/counts.tsv"
: > "$COUNTS"
count() { printf '%s\t%s\t%s\n' "$1" "$2" "$3" >> "$COUNTS"; }   # check, what, number
lines() { if [ -f "$1" ]; then grep -c '' "$1"; else echo 0; fi; }
have() { command -v "$1" >/dev/null 2>&1; }
# Search the Rust sources of the crate that git tracks (stray untracked copies are not
# audited). Each hit is tagged `code` or `test`: see docs/audits/tools/src_grep.py.
RG() { python3 "$ROOT/docs/audits/tools/src_grep.py" "$@"; }
code() { grep -c '^code' "$1"; }

{
  echo "commit: $(git rev-parse HEAD)"
  echo "branch: $(git rev-parse --abbrev-ref HEAD)"
  echo "date: $(date -u +%Y-%m-%dT%H:%MZ)"
  echo "os: $(uname -srm)"
  rustc --version; cargo --version; cargo clippy --version; git --version; python3 --version
  for t in cargo-deny cargo-audit gitleaks trufflehog; do
    if have "$t"; then
      case "$t" in
        gitleaks) echo "gitleaks $(gitleaks version 2>&1 | head -1)";;
        *) "$t" --version 2>&1 | head -1;;
      esac
    else echo "$t: MISSING"; fi
  done
} > "$OUT/versions.txt" 2>&1

# ---- 0.1 secrets and personal data in history ---------------------------------------
if have gitleaks; then
  gitleaks git --no-banner --redact --log-opts="--all" --report-format json --report-path "$OUT/0.1-gitleaks.json" . > "$OUT/0.1-gitleaks.log" 2>&1
  count 0.1 "gitleaks exit status" $?
  count 0.1 "gitleaks findings" "$(python3 -c 'import json,sys; print(len(json.load(open(sys.argv[1]))))' "$OUT/0.1-gitleaks.json" 2>/dev/null || echo ERROR)"
else count 0.1 "gitleaks findings" MISSING; fi
if have trufflehog; then
  # --no-verification: a found credential is not sent to the service that issued it.
  trufflehog git "file://$ROOT" --no-verification --no-update --json > "$OUT/0.1-trufflehog.jsonl" 2> "$OUT/0.1-trufflehog.log"
  count 0.1 "trufflehog exit status" $?
  count 0.1 "trufflehog findings (unverified)" "$(grep -c '"DetectorName"' "$OUT/0.1-trufflehog.jsonl")"
else count 0.1 "trufflehog findings (unverified)" MISSING; fi
count 0.1 "commits in all refs" "$(git rev-list --all --count)"
hist() {  # name, extended regex: added or removed lines in any commit of any ref
  git log --all -p --no-color --format='commit %h %ad %s' --date=short -G"$2" 2>/dev/null \
    | grep -E "^commit |^(\+\+\+|---) |^[+-].*($2)" > "$OUT/0.1-history-$1.txt"
  count 0.1 "history lines matching $1" "$(grep -cE "^[+-][^+-].*($2)" "$OUT/0.1-history-$1.txt")"
  count 0.1 "commits touching $1" "$(grep -c '^commit ' "$OUT/0.1-history-$1.txt")"
}
hist home-paths '/Users/[A-Za-z0-9._-]+|/home/[a-z][a-z0-9._-]+/'
hist key-shapes 'sk-ant-[A-Za-z0-9_-]{8,}|ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|AKIA[0-9A-Z]{16}|BEGIN [A-Z ]*PRIVATE KEY|xox[baprs]-[A-Za-z0-9-]{10,}'
hist emails '[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[a-z]{2,}'
git log --all --format='%an <%ae>%n%cn <%ce>' | sort | uniq -c | sort -rn > "$OUT/0.1-identities.txt"
count 0.1 "distinct author and committer identities" "$(lines "$OUT/0.1-identities.txt")"
git log --all --diff-filter=A --name-only --format= | sort -u > "$OUT/0.1-every-path-ever-added.txt"
count 0.1 "paths ever added" "$(lines "$OUT/0.1-every-path-ever-added.txt")"

# ---- 0.2 filesystem calls ----------------------------------------------------------
RG 'std::fs::|tokio::fs::|canonicalize|starts_with|\.join\(' > "$OUT/0.2-fs-sites.txt"
count 0.2 "grep hits (spec pattern), src, all lines" "$(lines "$OUT/0.2-fs-sites.txt")"
count 0.2 "grep hits (spec pattern), src, non-test lines" "$(code "$OUT/0.2-fs-sites.txt")"
RG '\bfs::[a-z_]+\(|File::(open|create|options)|OpenOptions|read_dir|read_link|symlink_metadata|\.metadata\(|\.exists\(|\.is_file\(|\.is_dir\(|canonicalize|rename\(|remove_(file|dir|dir_all)\(|create_dir(_all)?\(|hard_link|copy\(' > "$OUT/0.2-fs-calls-wide.txt"
count 0.2 "grep hits (every filesystem call form), src, all lines" "$(lines "$OUT/0.2-fs-calls-wide.txt")"
count 0.2 "grep hits (every filesystem call form), src, non-test lines" "$(code "$OUT/0.2-fs-calls-wide.txt")"
grep '^code' "$OUT/0.2-fs-calls-wide.txt" | cut -f2 | cut -d: -f1 | sort | uniq -c | sort -rn > "$OUT/0.2-fs-calls-by-file.txt"
count 0.2 "files with a filesystem call in non-test lines, src" "$(lines "$OUT/0.2-fs-calls-by-file.txt")"

# ---- 0.3 git invocation --------------------------------------------------------------
RG 'Command::new' > "$OUT/0.3-command-new.txt"
count 0.3 "Command::new sites, src, all lines" "$(lines "$OUT/0.3-command-new.txt")"
count 0.3 "Command::new sites, src, non-test lines" "$(code "$OUT/0.3-command-new.txt")"
RG 'env_clear|env_remove|\.env\(|\.envs\(|end-of-options|core\.hooksPath|core\.fsmonitor|safe\.directory|GIT_[A-Z_]+' > "$OUT/0.3-git-hardening-words.txt"
count 0.3 "lines naming a git hardening control, src" "$(lines "$OUT/0.3-git-hardening-words.txt")"
for c in gix git2; do
  cargo tree --locked -i "$c" > "$OUT/0.3-tree-$c.txt" 2>&1
  count 0.3 "cargo tree -i $c exit status" $?
done
grep -A1 -E '^name = "(gix|git2)"$' Cargo.lock > "$OUT/0.3-lock-versions.txt"

# ---- 0.4 authorization ---------------------------------------------------------------
RG 'fn [a-z_]*authori[sz]e|fn [a-z_]*reach|fn [a-z_]*allowed|fn [a-z_]*permit|fn caller' > "$OUT/0.4-decision-functions.txt"
count 0.4 "functions named like an authorization decision, src" "$(lines "$OUT/0.4-decision-functions.txt")"

# ---- 0.5 durable writes ----------------------------------------------------------------
RG 'fs::write\(|File::create\(|\.persist\(' > "$OUT/0.5-write-sites.txt"
count 0.5 "grep hits (spec pattern), src, all lines" "$(lines "$OUT/0.5-write-sites.txt")"
count 0.5 "grep hits (spec pattern), src, non-test lines" "$(code "$OUT/0.5-write-sites.txt")"
RG 'sync_all|sync_data|fsync|F_FULLFSYNC|rename\(|OpenOptions|create_new|\.write_all\(|core\.fsync' > "$OUT/0.5-durability-words.txt"
count 0.5 "lines with a write, sync or rename call, src, all lines" "$(lines "$OUT/0.5-durability-words.txt")"
count 0.5 "lines with a write, sync or rename call, src, non-test lines" "$(code "$OUT/0.5-durability-words.txt")"
count 0.5 "sync_all or sync_data lines, src, non-test lines" "$(grep '^code' "$OUT/0.5-durability-words.txt" | grep -cE 'sync_all|sync_data')"

# ---- 0.6 locks -------------------------------------------------------------------------
RG 'index\.lock|\.lock\(\)|try_lock|File::lock|\bflock\b|lock_exclusive|lock_shared|Mutex|RwLock|lease' > "$OUT/0.6-lock-sites.txt"
count 0.6 "lines naming a lock or lease, src, all lines" "$(lines "$OUT/0.6-lock-sites.txt")"
count 0.6 "lines naming a lock or lease, src, non-test lines" "$(code "$OUT/0.6-lock-sites.txt")"

# ---- 0.7, 0.8, 0.12 clippy with the opt-in lints -------------------------------------
# -W everywhere (the spec has -D for todo and unimplemented): with -D the first hit
# stops the build and hides the hits behind it. A hit of either still fails the check.
PANIC_LINTS="-W clippy::unwrap_used -W clippy::expect_used -W clippy::indexing_slicing -W clippy::string_slice -W clippy::panic -W clippy::unwrap_in_result -W clippy::panic_in_result_fn -W clippy::todo -W clippy::unimplemented"
STDOUT_LINTS="-W clippy::print_stdout -W clippy::print_stderr -W clippy::dbg_macro"
ERROR_LINTS="-W clippy::let_underscore_must_use -W clippy::unused_result_ok -W clippy::map_err_ignore"
# shellcheck disable=SC2086
cargo clippy --locked --lib --bins --all-features --message-format=json -- $PANIC_LINTS $STDOUT_LINTS $ERROR_LINTS \
  > "$OUT/clippy-non-test.json" 2> "$OUT/clippy-non-test.log"
count clippy "non-test run exit status" $?
# shellcheck disable=SC2086
cargo clippy --locked --all-targets --all-features --message-format=json -- $PANIC_LINTS $STDOUT_LINTS $ERROR_LINTS \
  > "$OUT/clippy-all-targets.json" 2> "$OUT/clippy-all-targets.log"
count clippy "all-targets run exit status" $?
python3 "$HITS" < "$OUT/clippy-non-test.json" > "$OUT/clippy-non-test.tsv"
python3 "$HITS" < "$OUT/clippy-all-targets.json" > "$OUT/clippy-all-targets.tsv"
pick() { grep -E "^clippy::($1)	" "$2" > "$3"; }
pick 'unwrap_used|expect_used|indexing_slicing|string_slice|panic|unwrap_in_result|panic_in_result_fn|todo|unimplemented' "$OUT/clippy-non-test.tsv" "$OUT/0.7-hits-non-test.tsv"
pick 'unwrap_used|expect_used|indexing_slicing|string_slice|panic|unwrap_in_result|panic_in_result_fn|todo|unimplemented' "$OUT/clippy-all-targets.tsv" "$OUT/0.7-hits-all-targets.tsv"
count 0.7 "panic-lint hits, all targets (the spec's command)" "$(lines "$OUT/0.7-hits-all-targets.tsv")"
count 0.7 "panic-lint hits, non-test code (lib and bin, tests compiled out)" "$(lines "$OUT/0.7-hits-non-test.tsv")"
cut -f1 "$OUT/0.7-hits-non-test.tsv" | sort | uniq -c | sort -rn > "$OUT/0.7-non-test-by-lint.txt"
cut -f2 "$OUT/0.7-hits-non-test.tsv" | sort | uniq -c | sort -rn > "$OUT/0.7-non-test-by-file.txt"
RG 'RefCell|\.truncate\(|\.split_off\(|\.replace_range\(|\.remove\(|\.swap_remove\(|\.drain\(|\.chunks(_exact)?\(|\.windows\(|duration_since|\.split_at(_mut)?\(|\.copy_from_slice\(|\.clone_from_slice\(|\.rotate_(left|right)\(|unreachable!|\.step_by\(|\.insert_str\(|\.set_len\(|\.exit\(|process::abort|\babs\(\)|\.pow\(|\bas (u8|u16|u32|usize|i32|i64|u64)\b' > "$OUT/0.7-residual-grep.txt"
count 0.7 "residual grep hits (no panic lint covers these), non-test src" "$(code "$OUT/0.7-residual-grep.txt")"

pick 'print_stdout|print_stderr|dbg_macro' "$OUT/clippy-non-test.tsv" "$OUT/0.8-hits-non-test.tsv"
count 0.8 "print_stdout hits, non-test" "$(grep -c '^clippy::print_stdout' "$OUT/0.8-hits-non-test.tsv")"
count 0.8 "print_stderr hits, non-test" "$(grep -c '^clippy::print_stderr' "$OUT/0.8-hits-non-test.tsv")"
count 0.8 "dbg_macro hits, non-test" "$(grep -c '^clippy::dbg_macro' "$OUT/0.8-hits-non-test.tsv")"
RG 'println!|print!\(|io::stdout|stdout\(\)|set_hook|panic *=|catch_unwind' > "$OUT/0.8-stdout-and-panic-words.txt"
count 0.8 "lines that print, take stdout or set a panic hook, src, all lines" "$(lines "$OUT/0.8-stdout-and-panic-words.txt")"
count 0.8 "lines that print, take stdout or set a panic hook, src, non-test lines" "$(code "$OUT/0.8-stdout-and-panic-words.txt")"
grep -nE '^\[profile|^panic|^overflow-checks' Cargo.toml > "$OUT/0.8-cargo-profile.txt"
count 0.8 "profile lines in Cargo.toml" "$(lines "$OUT/0.8-cargo-profile.txt")"

pick 'let_underscore_must_use|unused_result_ok|map_err_ignore' "$OUT/clippy-non-test.tsv" "$OUT/0.12-hits-non-test.tsv"
count 0.12 "discarded-error lint hits, non-test" "$(lines "$OUT/0.12-hits-non-test.tsv")"
RG '\.ok\(\)|unwrap_or_default\(\)|Err\(_\)\s*=>|filter_map\(Result::ok\)|let _ =|\.unwrap_or\(|\.unwrap_or_else\(\|_\||if let Ok\(|\.is_ok\(\)|\.is_err\(\)|\.flatten\(\)' > "$OUT/0.12-grep.txt"
count 0.12 "grep hits (spec pattern, widened), src, all lines" "$(lines "$OUT/0.12-grep.txt")"
count 0.12 "grep hits (spec pattern, widened), src, non-test lines" "$(code "$OUT/0.12-grep.txt")"

# ---- 0.9 dependencies ------------------------------------------------------------------
if have cargo-deny; then cargo deny --locked check > "$OUT/0.9-cargo-deny.txt" 2>&1; count 0.9 "cargo deny check exit status" $?; else count 0.9 "cargo deny check exit status" MISSING; fi
if have cargo-audit; then cargo audit > "$OUT/0.9-cargo-audit.txt" 2>&1; count 0.9 "cargo audit exit status" $?; else count 0.9 "cargo audit exit status" MISSING; fi
for c in serde_yaml serde_yml yaml-rust yaml-rust2; do
  cargo tree --locked -i "$c" > "$OUT/0.9-tree-$c.txt" 2>&1
  count 0.9 "cargo tree -i $c exit status (non-zero means absent)" $?
done
cargo tree --locked -e features -i serde_json > "$OUT/0.9-tree-serde_json-features.txt" 2>&1
count 0.9 "serde_json raw_value feature lines" "$(grep -c 'raw_value' "$OUT/0.9-tree-serde_json-features.txt")"
grep -A1 -E '^name = "(serde_json|rmcp)"$' Cargo.lock > "$OUT/0.9-lock-versions.txt"
cargo tree --locked --depth 1 --prefix none | sort -u > "$OUT/0.9-direct-dependencies.txt"
count 0.9 "direct dependencies (incl. dev)" "$(( $(lines "$OUT/0.9-direct-dependencies.txt") - 1 ))"
count 0.9 "packages in Cargo.lock" "$(grep -c '^\[\[package\]\]' Cargo.lock)"
count 0.9 "Cargo.lock tracked by git (1 = yes)" "$(git ls-files Cargo.lock | grep -c .)"
grep -nE '^(yanked|unknown-registry|unknown-git|wildcards|vulnerability|unmaintained|unsound|notice|severity-threshold)' deny.toml > "$OUT/0.9-deny-keys.txt"

# ---- 0.10 unsafe -----------------------------------------------------------------------
git grep -nw 'unsafe' -- '*.rs' > "$OUT/0.10-unsafe-word.txt"
count 0.10 "lines with the word unsafe, tracked .rs files" "$(lines "$OUT/0.10-unsafe-word.txt")"
count 0.10 "unsafe blocks, fns, impls or traits" "$(grep -cE 'unsafe *(\{|fn|impl|trait|extern)' "$OUT/0.10-unsafe-word.txt")"
count 0.10 "forbid(unsafe_code) attributes" "$(git grep -cE 'forbid\(unsafe_code\)' -- '*.rs' | wc -l | tr -d ' ')"
RG 'transmute|from_utf8_unchecked|set_var|remove_var|mmap|Mmap' > "$OUT/0.10-risky-names.txt"
count 0.10 "transmute, unchecked, set_var or mmap names, src" "$(lines "$OUT/0.10-risky-names.txt")"

# ---- 0.11 credentials ------------------------------------------------------------------
RG '#\[instrument' > "$OUT/0.11-instrument.txt"
count 0.11 "#[instrument] attributes, src" "$(lines "$OUT/0.11-instrument.txt")"
RG -i 'credential|token|bearer|secret|authorization|constant_time|ct_eq|subtle|0o600|set_permissions|mode\(' > "$OUT/0.11-credential-words.txt"
count 0.11 "lines naming a credential, src, all lines" "$(lines "$OUT/0.11-credential-words.txt")"
count 0.11 "lines naming a credential, src, non-test lines" "$(code "$OUT/0.11-credential-words.txt")"

echo "wrote $COUNTS"
column -t -s "$(printf '\t')" "$COUNTS"
