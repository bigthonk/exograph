#!/usr/bin/env bash
# The mechanical checks of tier P1 of docs/audits/rust-audit-spec.md.
#
#   CARGO_TARGET_DIR=/path/outside/the/repository docs/audits/run-p1.sh <output directory>
#
# Run it from the repository root, on the commit to audit. It changes nothing in the
# repository: every command reads, and every result is written under the output
# directory, which must be OUTSIDE the repository. Build artifacts go where
# CARGO_TARGET_DIR says, which must be set and must also be outside the repository.
# Cargo runs offline (CARGO_NET_OFFLINE=true): fetch the dependencies once beforehand
# (cargo fetch --locked, and the same in docs/audits/harness/2026-12-p1-fuzz, which has
# a Cargo.lock of its own) and the script needs no network.
#
# It answers "what do the tools say", not "does the check pass": a person or an agent
# classifies each hit afterwards (docs/audits/README.md). Rows 1.6, 1.9 and 1.10 have
# no mechanical command in the specification; the script records whether the pieces
# they need exist, and builds the fuzz targets of docs/audits/harness/2026-12-p1-fuzz
# without running them. Tests that kill, cancel or load the server are not run here.
#
# Tools: cargo with clippy, git, python3, cargo-mutants and cargo-nextest; cargo-fuzz
# and a nightly toolchain for the inventory and build of 1.10. Install them with
#   cargo install --locked cargo-mutants cargo-nextest cargo-fuzz
#   rustup toolchain install nightly --profile minimal
# A missing tool is reported as MISSING.
#
# The searches read the Rust files that git tracks under src/, except the parser
# fixtures under src/syntax/fixtures/ (sample programs in eleven languages, not part of
# the crate). Each hit is tagged `code` or `test` (docs/audits/tools/src_grep.py); the
# async rows also say which function each hit is in and whether it runs on the async
# runtime (docs/audits/tools/async_context.py).
set -u
OUT="${1:?usage: CARGO_TARGET_DIR=<dir> docs/audits/run-p1.sh <output directory outside the repository>}"
ROOT="$(git rev-parse --show-toplevel)" || exit 2
cd "$ROOT" || exit 2
mkdir -p "$OUT" || exit 2
OUT="$(cd "$OUT" && pwd)"
case "$OUT/" in "$ROOT"/*) echo "the output directory must be outside the repository" >&2; exit 2;; esac
: "${CARGO_TARGET_DIR:?set CARGO_TARGET_DIR to a directory outside the repository}"
mkdir -p "$CARGO_TARGET_DIR" || exit 2
TD="$(cd "$CARGO_TARGET_DIR" && pwd)"
case "$TD/" in "$ROOT"/*) echo "CARGO_TARGET_DIR must be outside the repository" >&2; exit 2;; esac
export CARGO_TARGET_DIR="$TD" CARGO_NET_OFFLINE=true PYTHONDONTWRITEBYTECODE=1
TOOLS="$ROOT/docs/audits/tools"
COUNTS="$OUT/counts.tsv"
: > "$COUNTS"
count() { printf '%s\t%s\t%s\n' "$1" "$2" "$3" >> "$COUNTS"; }   # check, what, number
lines() { if [ -f "$1" ]; then grep -c '' "$1"; else echo 0; fi; }
have() { command -v "$1" >/dev/null 2>&1; }
code() { grep -c '^code' "$1"; }
SRC=('src/*.rs' ':(exclude)src/syntax/fixtures/**')
# RG <pattern>: one line per hit, `code|test <TAB> file:line:text`.
RG() { python3 "$TOOLS/src_grep.py" "$@" "${SRC[@]}"; }
# RGA <pattern>: the same hits, `code|test <TAB> file:line <TAB> fn <TAB> context <TAB> text`.
RGA() { RG "$@" | python3 "$TOOLS/async_context.py"; }
# Hits of an RGA file whose context is on the runtime (async fn or async block), non-test.
onrt() { grep -cE '^code	[^	]*	[^	]*	async-(fn|block)	' "$1"; }
git status --porcelain --ignored > "$OUT/git-status-before.txt"

{
  echo "commit: $(git rev-parse HEAD)"
  echo "branch: $(git rev-parse --abbrev-ref HEAD)"
  echo "date: $(date -u +%Y-%m-%dT%H:%MZ)"
  echo "os: $(uname -srm)"
  rustc --version; cargo --version; cargo clippy --version; git --version; python3 --version
  for t in cargo-mutants cargo-nextest cargo-fuzz; do
    if have "$t"; then cargo "${t#cargo-}" --version 2>&1 | head -1; else echo "$t: MISSING"; fi
  done
  if rustup toolchain list 2>/dev/null | grep -q '^nightly'; then
    echo "nightly: $(rustc +nightly --version)"; echo "nightly: $(cargo +nightly --version)"
  else echo "nightly: MISSING"; fi
} > "$OUT/versions.txt" 2>&1

# ---- 1.1 blocking calls on runtime workers -------------------------------------------
python3 "$TOOLS/async_context.py" --regions "${SRC[@]}" > "$OUT/1.1-async-regions.txt"
count 1.1 "async fns, non-test" "$(grep -c '^code	async-fn' "$OUT/1.1-async-regions.txt")"
count 1.1 "async blocks, non-test" "$(grep -c '^code	async-block' "$OUT/1.1-async-regions.txt")"
count 1.1 "closures handed to spawn_blocking or thread::spawn, non-test" "$(grep -c '^code	offloaded' "$OUT/1.1-async-regions.txt")"
RGA 'std::fs::|tokio::fs::|\bfs::[a-z_]+\(|File::(open|create|options)|OpenOptions|read_dir|Command::new|\.output\(\)|\.status\(\)|\.wait\(\)|wait_timeout|thread::sleep|block_on|blocking_(recv|send|lock|read|write)|\.recv\(\)|recv_timeout|\.join\(\)|read_to_string|read_to_end|gix::(open|discover)|Connection::open|open_with_flags|\.lock\(\)' > "$OUT/1.1-blocking-calls.txt"
count 1.1 "blocking-call grep hits, src, all lines" "$(lines "$OUT/1.1-blocking-calls.txt")"
count 1.1 "blocking-call grep hits, src, non-test lines" "$(code "$OUT/1.1-blocking-calls.txt")"
count 1.1 "blocking-call grep hits written in an async fn or block, non-test (callees not followed)" "$(onrt "$OUT/1.1-blocking-calls.txt")"
RGA 'spawn_blocking|thread::spawn|thread::Builder|rayon|Semaphore|max_blocking_threads' > "$OUT/1.1-offload-sites.txt"
count 1.1 "spawn_blocking, thread or rayon sites, src, non-test lines" "$(code "$OUT/1.1-offload-sites.txt")"
RG 'new_current_thread|new_multi_thread|worker_threads|max_blocking_threads|thread_keep_alive|#\[tokio::(main|test)|enable_all|enable_io|enable_time' > "$OUT/1.1-runtime-builders.txt"
count 1.1 "runtime builder lines, src, non-test lines" "$(code "$OUT/1.1-runtime-builders.txt")"
grep -nE '^tokio *=' Cargo.toml > "$OUT/1.1-tokio-features.txt"
count 1.1 "tokio dependency lines in Cargo.toml" "$(lines "$OUT/1.1-tokio-features.txt")"
{ ls -l clippy.toml .clippy.toml 2>&1; grep -nE 'disallowed|await-holding' clippy.toml .clippy.toml Cargo.toml 2>&1; } > "$OUT/1.1-clippy-config.txt"
count 1.1 "clippy.toml or .clippy.toml at the root (1 = yes)" "$( (test -f clippy.toml || test -f .clippy.toml) && echo 1 || echo 0)"
count 1.1 "disallowed-methods or disallowed-types settings" "$(cat clippy.toml .clippy.toml 2>/dev/null | grep -cE '^ *disallowed-(methods|types)')"
cargo tree --locked -i console-subscriber > "$OUT/1.1-tree-console-subscriber.txt" 2>&1
count 1.1 "cargo tree -i console-subscriber exit status (non-zero means absent)" $?

# ---- 1.2 guards across .await, lock order, poison -------------------------------------
# One clippy run per scope with the four P1 lints; 1.11 reads the same runs.
# await_holding_invalid_type reports nothing unless clippy.toml lists types under
# `await-holding-invalid-types` (its default is the empty list): the spec asks for
# "configured types", and 1.1-clippy-config.txt shows whether any are configured.
# iter_over_hash_type sees only `for` loops over a HashMap or HashSet, not
# .iter().map(...) chains.
P1_LINTS="-W clippy::await_holding_lock -W clippy::await_holding_refcell_ref -W clippy::await_holding_invalid_type -W clippy::iter_over_hash_type"
# shellcheck disable=SC2086
cargo clippy --locked --lib --bins --all-features --message-format=json -- $P1_LINTS \
  > "$OUT/clippy-non-test.json" 2> "$OUT/clippy-non-test.log"
count clippy "non-test run exit status" $?
count clippy "non-test run finished with success (1 = yes)" "$(grep -c '"reason":"build-finished","success":true' "$OUT/clippy-non-test.json")"
# shellcheck disable=SC2086
cargo clippy --locked --all-targets --all-features --message-format=json -- $P1_LINTS \
  > "$OUT/clippy-all-targets.json" 2> "$OUT/clippy-all-targets.log"
count clippy "all-targets run exit status" $?
count clippy "all-targets run finished with success (1 = yes)" "$(grep -c '"reason":"build-finished","success":true' "$OUT/clippy-all-targets.json")"
python3 "$TOOLS/clippy_hits.py" < "$OUT/clippy-non-test.json" > "$OUT/clippy-non-test.tsv"
python3 "$TOOLS/clippy_hits.py" < "$OUT/clippy-all-targets.json" > "$OUT/clippy-all-targets.tsv"
count clippy "clippy hits of any lint, non-test" "$(lines "$OUT/clippy-non-test.tsv")"
count clippy "clippy hits of any lint, all targets" "$(lines "$OUT/clippy-all-targets.tsv")"
# pick <lint alternation> <clippy tsv> <out>: `file:line:column <TAB> lint <TAB> message`.
pick() { grep -E "^clippy::($1)	" "$2" | awk -F'\t' '{print $2 ":" $3 ":" $4 "\t" $1 "\t" $5}' > "$3"; }
for scope in non-test all-targets; do
  pick 'await_holding_lock|await_holding_refcell_ref|await_holding_invalid_type' "$OUT/clippy-$scope.tsv" "$OUT/1.2-await-holding-$scope.txt"
  for l in await_holding_lock await_holding_refcell_ref await_holding_invalid_type; do
    count 1.2 "clippy::$l hits, $scope" "$(grep -c "	clippy::$l	" "$OUT/1.2-await-holding-$scope.txt")"
  done
done
# Functions that hand out a guard, so that calls through them are found too.
HELPERS="$(RG 'fn [a-z_]+\([^)]*\) -> (std::sync::)?(MutexGuard|RwLockReadGuard|RwLockWriteGuard|RefMut|Ref)<' \
  | grep -oE 'fn [a-z_]+' | cut -d' ' -f2 | sort -u | paste -sd'|' -)"
echo "${HELPERS:-}" | tr '|' '\n' > "$OUT/1.2-guard-helpers.txt"
count 1.2 "functions that return a lock guard, src" "$(grep -c . "$OUT/1.2-guard-helpers.txt")"
RGA "\.lock\(\)|\.read\(\)|\.write\(\)|try_lock|\.wait(_timeout|_while)?\(${HELPERS:+|\b($HELPERS)\(}" > "$OUT/1.2-lock-calls.txt"
count 1.2 "grep hits (spec pattern plus guard helpers and Condvar waits), src, all lines" "$(lines "$OUT/1.2-lock-calls.txt")"
count 1.2 "grep hits (spec pattern plus guard helpers and Condvar waits), src, non-test lines" "$(code "$OUT/1.2-lock-calls.txt")"
count 1.2 "of which written in an async fn or block, non-test" "$(onrt "$OUT/1.2-lock-calls.txt")"
RG 'Mutex|RwLock|Condvar|RefCell|DashMap|parking_lot|OnceLock|LazyLock|OnceCell|Lazy<|static mut|AtomicBool|AtomicUsize|AtomicU64' > "$OUT/1.2-lock-types.txt"
count 1.2 "lines naming a lock, cell or atomic type, src, non-test lines" "$(code "$OUT/1.2-lock-types.txt")"
# What follows each acquisition in non-test code, read up to three lines on (rustfmt
# often breaks the chain after .lock()): the poison policy in use. One line per hit
# (`file:line <TAB> call <TAB> what follows`), then a tally.
python3 - "$OUT/1.2-lock-calls.txt" "${HELPERS:-}" > "$OUT/1.2-poison-policy.txt" <<'PY'
import collections, re, sys
helpers = [h for h in sys.argv[2].split("|") if h]
call = re.compile(r"(\.(lock|read|write|try_lock)\(\)|\b(" + "|".join(helpers or ["$^"]) + r")\([^()]*\))")
nxt = re.compile(r"\s*(\.\s*[a-z_]+\s*\(|\?|;|\)|\{|,|\.[a-z_]+\b)")
tally, rows, src = collections.Counter(), [], {}
for raw in open(sys.argv[1]):
    f = raw.rstrip("\n").split("\t")
    if len(f) < 5 or f[0] != "code":
        continue
    name, line = f[1].rsplit(":", 1)
    text = src.setdefault(name, open(name, encoding="utf-8").read().split("\n"))
    window = " ".join(t.strip() for t in text[int(line) - 1:int(line) + 3])
    for m in call.finditer(text[int(line) - 1]):
        rest = window[window.find(m.group(0)) + len(m.group(0)):]
        n = nxt.match(rest)
        after = re.sub(r"\s+", "", n.group(1)) if n else "(other)"
        if re.search(r"\bOk\(\s*[A-Za-z_ ]*\)\s*=\s*[^=]*$", text[int(line) - 1][:m.start()]):
            after = "matched as Ok(..) (a poisoned lock takes the other branch)"
        elif re.search(r"\bfn\s+$", text[int(line) - 1][:m.start()]):
            after = "(the helper's own definition)"
        rows.append(f"{f[1]}\t{m.group(0)}\t{after}")
        tally[after] += 1
print("\n".join(rows))
print()
for after, n in tally.most_common():
    print(f"{n}\tfollowed by {after}")
PY
RG 'PoisonError|into_inner\(\)|is_poisoned|clear_poison|poison' > "$OUT/1.2-poison-words.txt"
count 1.2 "lines naming poison handling, src, non-test lines" "$(code "$OUT/1.2-poison-words.txt")"
for c in parking_lot dashmap; do
  cargo tree --locked -i "$c" > "$OUT/1.2-tree-$c.txt" 2>&1
  count 1.2 "cargo tree -i $c exit status (non-zero means absent)" $?
done

# ---- 1.3 cancellation -------------------------------------------------------------------
RGA 'select!|timeout\(|try_join|\.abort\(' > "$OUT/1.3-spec-pattern.txt"
count 1.3 "grep hits (spec pattern), src, all lines" "$(lines "$OUT/1.3-spec-pattern.txt")"
count 1.3 "grep hits (spec pattern), src, non-test lines" "$(code "$OUT/1.3-spec-pattern.txt")"
RGA 'select!|timeout|try_join|join!|\.abort\(|AbortHandle|abort_handle|CancellationToken|JoinSet|JoinHandle|shutdown|graceful|tokio::time::|\.write_all\(|\.read_exact\(|\.read_to_end\(|\.read_to_string\(|\.send\(|\.await' > "$OUT/1.3-cancellation-words.txt"
count 1.3 "lines naming a cancel point, timer or cancel-unsafe call, src, non-test lines" "$(code "$OUT/1.3-cancellation-words.txt")"
count 1.3 "of which written in an async fn or block, non-test" "$(onrt "$OUT/1.3-cancellation-words.txt")"
count 1.3 ".await points, src, non-test lines" "$(grep '^code' "$OUT/1.3-cancellation-words.txt" | grep -c '\.await')"

# ---- 1.4 detached tasks, panic visibility, shutdown -------------------------------------
RGA 'tokio::spawn\(|spawn_blocking\(|thread::spawn\(' > "$OUT/1.4-spec-pattern.txt"
count 1.4 "grep hits (spec pattern), src, all lines" "$(lines "$OUT/1.4-spec-pattern.txt")"
count 1.4 "grep hits (spec pattern), src, non-test lines" "$(code "$OUT/1.4-spec-pattern.txt")"
RGA '\bspawn(_blocking|_local|_scoped)?\(|thread::Builder|JoinHandle|\.join\(\)|JoinSet|TaskTracker|set_hook|take_hook|catch_unwind|resume_unwind|UnhandledPanic|unhandled_panic|signal|ctrl_c|SIG(INT|TERM|HUP|PIPE)|stdin|process::exit|ExitCode|\.flush\(' > "$OUT/1.4-lifecycle-words.txt"
count 1.4 "lines naming a task, join, panic hook, signal, stdin or exit, src, non-test lines" "$(code "$OUT/1.4-lifecycle-words.txt")"
count 1.4 "panic hook lines (set_hook or take_hook), src, non-test lines" "$(grep '^code' "$OUT/1.4-lifecycle-words.txt" | grep -cE 'set_hook|take_hook')"
grep -nE '^\[profile|^panic|^overflow-checks|^debug|^lto|^codegen-units' Cargo.toml > "$OUT/1.4-cargo-profile.txt"
count 1.4 "panic = lines in Cargo.toml" "$(grep -c 'panic' "$OUT/1.4-cargo-profile.txt")"
count 1.4 "tokio signal feature enabled (1 = yes)" "$(grep -c '"signal"' "$OUT/1.1-tokio-features.txt")"

# ---- 1.5 unbounded queues, fan-out --------------------------------------------------------
RGA 'unbounded_channel|unbounded\(|mpsc::channel\(\)|join_all|FuturesUnordered' > "$OUT/1.5-spec-pattern.txt"
count 1.5 "grep hits (spec pattern), src, all lines" "$(lines "$OUT/1.5-spec-pattern.txt")"
count 1.5 "grep hits (spec pattern), src, non-test lines" "$(code "$OUT/1.5-spec-pattern.txt")"
# std::sync::mpsc::channel is unbounded too; the spec's pattern misses a turbofish
# (channel::<()>()) and an imported name.
RGA '\bchannel(::<[^(]*>)?\(|sync_channel\(|unbounded|join_all|FuturesUnordered|buffer_unordered|Semaphore|JoinSet|VecDeque|ConnectionLimits|max_conn|MAX_[A-Z_]*(CONN|SESSION|QUEUE|PENDING|INFLIGHT|THREAD|TASK)' > "$OUT/1.5-queue-words.txt"
count 1.5 "lines naming a channel, queue, fan-out or its bound, src, non-test lines" "$(code "$OUT/1.5-queue-words.txt")"
count 1.5 "channel constructors, src, non-test lines" "$(grep '^code' "$OUT/1.5-queue-words.txt" | grep -cE '\bchannel(::<[^(]*>)?\(|sync_channel\(|unbounded_channel')"

# ---- 1.6 watcher (no mechanical command in the spec: inventory only) ----------------------
cargo tree --locked -i notify > "$OUT/1.6-tree-notify.txt" 2>&1
count 1.6 "cargo tree -i notify exit status (non-zero means absent)" $?
RGA 'notify::|Watcher|inotify|FSEvent|kqueue|\bwatch|rescan|reconcil|poll_interval|\btick\b|nudge' > "$OUT/1.6-watch-words.txt"
count 1.6 "lines naming a watcher, rescan or tick, src, non-test lines" "$(code "$OUT/1.6-watch-words.txt")"

# ---- 1.7 input limits -------------------------------------------------------------------
python3 "$TOOLS/serde_items.py" "${SRC[@]}" > "$OUT/1.7-deserialize-items.txt"
count 1.7 "items deriving Deserialize, src, non-test" "$(code "$OUT/1.7-deserialize-items.txt")"
count 1.7 "of which with deny_unknown_fields, non-test" "$(grep '^code' "$OUT/1.7-deserialize-items.txt" | grep -c 'deny_unknown_fields yes')"
RG 'deny_unknown_fields' > "$OUT/1.7-deny-unknown-fields.txt"
count 1.7 "deny_unknown_fields lines, src, all lines" "$(lines "$OUT/1.7-deny-unknown-fields.txt")"
RG '#\[serde\(' > "$OUT/1.7-serde-attributes.txt"
count 1.7 "#[serde(...)] attribute lines, src, all lines" "$(lines "$OUT/1.7-serde-attributes.txt")"
count 1.7 "#[serde(...)] attribute lines, src, non-test lines" "$(code "$OUT/1.7-serde-attributes.txt")"
grep '^code' "$OUT/1.7-serde-attributes.txt" | cut -d: -f3- | grep -oE '(deny_unknown_fields|default|flatten|untagged|tag *=|rename_all|rename|skip_serializing_if|skip_deserializing|skip|alias|borrow|with|deserialize_with|other|transparent)' \
  | sort | uniq -c | sort -rn > "$OUT/1.7-serde-attribute-kinds.txt"
RG 'serde_json::from_(str|slice|reader|value)|from_value(::<[^(]*>)?\(|toml::from_str|toml::de::|Deserialize::deserialize|DeTable|DeValue' > "$OUT/1.7-deserialize-sites.txt"
count 1.7 "deserialization call sites, src, non-test lines" "$(code "$OUT/1.7-deserialize-sites.txt")"
RG 'additionalProperties|maxLength|maxItems|maximum|minimum|MAX_[A-Z0-9_]+|\blimit|size_limit|dfa_size_limit|nest_limit|RegexBuilder|Regex::new|\bdepth|too (large|long|big|deep|many)' > "$OUT/1.7-limit-words.txt"
count 1.7 "lines naming a limit, schema bound or regex constructor, src, non-test lines" "$(code "$OUT/1.7-limit-words.txt")"
RG '(const|static) +[A-Z0-9_]*(MAX|LIMIT|CAP|BUDGET|DEPTH)[A-Z0-9_]*\b' > "$OUT/1.7-limit-constants.txt"
count 1.7 "constants named MAX, LIMIT, CAP, BUDGET or DEPTH, src, non-test lines" "$(code "$OUT/1.7-limit-constants.txt")"
grep -noE '"(additionalProperties|maxLength|minLength|maxItems|minItems|maximum|minimum|pattern|maxProperties)" *: *[^,}]*' docs/contract/tools-v2.json > "$OUT/1.7-tool-schema-bounds.txt"
count 1.7 "bounds in docs/contract/tools-v2.json (additionalProperties, max/min, pattern)" "$(lines "$OUT/1.7-tool-schema-bounds.txt")"
for k in additionalProperties maxLength maxItems maximum pattern; do
  count 1.7 "tools-v2.json \"$k\" occurrences" "$(grep -c "\"$k\"" "$OUT/1.7-tool-schema-bounds.txt")"
done

# ---- 1.8 mutants ----------------------------------------------------------------------
# --list only parses the sources; it builds and runs nothing. The modules are the ones
# the P1 task names: paths, writes, git and authorization.
M8=(src/util.rs src/vault/query.rs src/vault/authors.rs src/vault/parse.rs src/vault/append.rs
    src/vault/writelog.rs src/vault/index.rs src/git/mod.rs src/git/mirror.rs src/mcp/http.rs)
while IFS= read -r f; do M8+=("$f"); done < <(git ls-files 'src/access/*.rs')
if have cargo-mutants; then
  cargo mutants --version > "$OUT/1.8-mutants-version.txt" 2>&1
  cargo mutants --list > "$OUT/1.8-mutants-list-all.txt" 2> "$OUT/1.8-mutants-list-all.log"
  count 1.8 "cargo mutants --list exit status, whole crate" $?
  count 1.8 "mutants, whole crate" "$(lines "$OUT/1.8-mutants-list-all.txt")"
  FARGS=(); for f in "${M8[@]}"; do FARGS+=(-f "$f"); done
  cargo mutants --list "${FARGS[@]}" > "$OUT/1.8-mutants-list.txt" 2> "$OUT/1.8-mutants-list.log"
  count 1.8 "cargo mutants --list exit status, P1 modules" $?
  count 1.8 "mutants, P1 modules" "$(lines "$OUT/1.8-mutants-list.txt")"
  for f in "${M8[@]}"; do printf '%s\t%s\n' "$f" "$(grep -c "^$f:" "$OUT/1.8-mutants-list.txt")"; done > "$OUT/1.8-mutants-per-file.tsv"
  count 1.8 "P1 module files" "$(lines "$OUT/1.8-mutants-per-file.tsv")"
  count 1.8 "P1 module files with no mutant" "$(awk -F'\t' '$2 == 0' "$OUT/1.8-mutants-per-file.tsv" | grep -c .)"
  cut -d: -f1 "$OUT/1.8-mutants-list-all.txt" | sort | uniq -c | sort -rn > "$OUT/1.8-mutants-all-by-file.txt"
else count 1.8 "cargo mutants --list exit status, whole crate" MISSING; fi
RG 'mutants::skip|cfg_attr\(test, *mutants' > "$OUT/1.8-mutants-skip.txt"
count 1.8 "#[mutants::skip] lines, src" "$(lines "$OUT/1.8-mutants-skip.txt")"
count 1.8 ".cargo/mutants.toml exists (1 = yes)" "$(test -f .cargo/mutants.toml && echo 1 || echo 0)"
# The test count the spec's rule 8 refers to. Builds every test target (into
# CARGO_TARGET_DIR); runs none.
if have cargo-nextest; then
  cargo nextest list --workspace --locked --run-ignored all --message-format oneline > "$OUT/1.8-nextest-list.txt" 2> "$OUT/1.8-nextest-list.log"
  count 1.8 "cargo nextest list exit status" $?
  count 1.8 "tests, including ignored (nextest list)" "$(lines "$OUT/1.8-nextest-list.txt")"
  cargo nextest list --workspace --locked --run-ignored only --message-format oneline > "$OUT/1.8-nextest-list-ignored.txt" 2>> "$OUT/1.8-nextest-list.log"
  count 1.8 "ignored tests (nextest list --run-ignored only)" "$(lines "$OUT/1.8-nextest-list-ignored.txt")"
else count 1.8 "cargo nextest list exit status" MISSING; fi

# ---- 1.9 and 1.10 property tests and fuzzing (inventory only) -----------------------------
for c in proptest proptest-state-machine quickcheck arbitrary libfuzzer-sys; do
  count 1.9-1.10 "Cargo.lock packages named $c" "$(grep -c "^name = \"$c\"$" Cargo.lock)"
done
count 1.9 "proptest-regressions directories tracked" "$(git ls-files | grep -c '/proptest-regressions/\|^proptest-regressions/')"
count 1.10 "fuzz/ directory exists (1 = yes)" "$(test -d fuzz && echo 1 || echo 0)"
# The fuzz targets of this tier are the harness package under docs/audits/harness/, not
# a fuzz/ directory: list them and build them, so a change that breaks a target shows
# here. The build goes under CARGO_TARGET_DIR, outside the repository.
FUZZ_DIR=docs/audits/harness/2026-12-p1-fuzz
count 1.10 "$FUZZ_DIR exists (1 = yes)" "$(test -f "$FUZZ_DIR/Cargo.toml" && echo 1 || echo 0)"
if have cargo-fuzz && rustup toolchain list 2>/dev/null | grep -q '^nightly'; then
  cargo +nightly fuzz list --fuzz-dir "$FUZZ_DIR" > "$OUT/1.10-fuzz-list.txt" 2>&1
  count 1.10 "cargo +nightly fuzz list --fuzz-dir $FUZZ_DIR exit status" $?
  count 1.10 "fuzz targets listed" "$(lines "$OUT/1.10-fuzz-list.txt")"
  cargo +nightly fuzz build --fuzz-dir "$FUZZ_DIR" --target-dir "$TD/fuzz" > "$OUT/1.10-fuzz-build.log" 2>&1
  count 1.10 "cargo +nightly fuzz build --fuzz-dir $FUZZ_DIR exit status" $?
else
  count 1.10 "cargo +nightly fuzz list exit status" MISSING
  count 1.10 "cargo +nightly fuzz build exit status" MISSING
fi

# ---- 1.11 nondeterministic output ---------------------------------------------------------
for scope in non-test all-targets; do
  pick 'iter_over_hash_type' "$OUT/clippy-$scope.tsv" "$OUT/1.11-iter-over-hash-type-$scope.txt"
  count 1.11 "clippy::iter_over_hash_type hits, $scope" "$(lines "$OUT/1.11-iter-over-hash-type-$scope.txt")"
done
cut -d: -f1 "$OUT/1.11-iter-over-hash-type-non-test.txt" | sort | uniq -c | sort -rn > "$OUT/1.11-iter-over-hash-type-by-file.txt"
RGA 'read_dir|WalkDir|SystemTime::now|Utc::now|par_iter' > "$OUT/1.11-spec-pattern.txt"
count 1.11 "grep hits (spec pattern), src, all lines" "$(lines "$OUT/1.11-spec-pattern.txt")"
count 1.11 "grep hits (spec pattern), src, non-test lines" "$(code "$OUT/1.11-spec-pattern.txt")"
RG 'HashMap|HashSet|RandomState|Instant::now|SystemTime|UNIX_EPOCH|getrandom|available_parallelism|sort_unstable|\.keys\(\)|\.values\(\)' > "$OUT/1.11-order-words.txt"
count 1.11 "lines naming a hash container, clock, random source or unstable sort, src, non-test lines" "$(code "$OUT/1.11-order-words.txt")"
count 1.11 "HashMap or HashSet lines, src, non-test lines" "$(grep '^code' "$OUT/1.11-order-words.txt" | grep -cE 'HashMap|HashSet')"
# The goldens. The spec's 1,548 are recorded answers kept outside the repository
# (docs/decisions/2026-12-11-schema-1-withdrawn.md: three sets of 1,548, 2,637 and 4,105
# files). What the repository itself holds:
git ls-files | grep -iE 'golden|snapshot|\.snap$|expected|recorded' > "$OUT/1.11-goldens-tracked.txt"
count 1.11 "tracked files named like a golden (golden, snapshot, .snap, expected, recorded)" "$(lines "$OUT/1.11-goldens-tracked.txt")"
git ls-files fixtures src/syntax/fixtures tests | grep -v '\.rs$' > "$OUT/1.11-fixture-files.txt"
git ls-files src/syntax/fixtures | grep '\.rs$' >> "$OUT/1.11-fixture-files.txt"
count 1.11 "tracked fixture files (fixtures/, src/syntax/fixtures/, non-Rust files under tests/)" "$(lines "$OUT/1.11-fixture-files.txt")"
python3 "$TOOLS/src_grep.py" 'include_str!|include_bytes!' 'src/*.rs' 'tests/*.rs' > "$OUT/1.11-include-sites.txt"
count 1.11 "include_str!/include_bytes! lines, src and tests" "$(lines "$OUT/1.11-include-sites.txt")"
git grep -n -i 'recorded answers\|1,548' -- docs ':(exclude)docs/audits/*' > "$OUT/1.11-goldens-docs.txt"
count 1.11 "lines in docs/ (outside docs/audits/) naming the recorded answers" "$(lines "$OUT/1.11-goldens-docs.txt")"

# ---- 1.12 lint and CI configuration ------------------------------------------------------
grep -nE '^\[(workspace\.)?lints|^lints|^(unsafe_code|[a-z_]+) *= *"(allow|warn|deny|forbid)"|^workspace *= *true|^\[workspace\]|^members|^rust-version' Cargo.toml > "$OUT/1.12-cargo-lints.txt"
count 1.12 "[workspace.lints] tables in Cargo.toml" "$(grep -c '^\[workspace\.lints' Cargo.toml)"
count 1.12 "[lints.*] tables in Cargo.toml" "$(grep -cE '^\[lints' Cargo.toml)"
count 1.12 "lints.workspace = true lines" "$(grep -cE '^\[lints\]|^workspace *= *true' Cargo.toml)"
count 1.12 "crate manifests tracked (Cargo.toml files)" "$(git ls-files | grep -c 'Cargo\.toml$')"
python3 "$TOOLS/src_grep.py" '#!?\[(allow|expect)\(|#!?\[cfg_attr\([^]]*(allow|expect)\(' 'src/*.rs' 'tests/*.rs' > "$OUT/1.12-allow-expect.txt"
count 1.12 "#[allow( lines, src and tests" "$(grep -c '#\[allow(' "$OUT/1.12-allow-expect.txt")"
count 1.12 "#[expect( lines, src and tests" "$(grep -c '#\[expect(' "$OUT/1.12-allow-expect.txt")"
count 1.12 "#![allow( lines (crate or module level), src and tests" "$(grep -c '#!\[allow(' "$OUT/1.12-allow-expect.txt")"
count 1.12 "#![expect( lines (crate or module level), src and tests" "$(grep -c '#!\[expect(' "$OUT/1.12-allow-expect.txt")"
count 1.12 "allow/expect lines with a reason =" "$(grep -c 'reason *=' "$OUT/1.12-allow-expect.txt")"
grep -oE '(allow|expect)\([^)]*\)' "$OUT/1.12-allow-expect.txt" | sort | uniq -c | sort -rn > "$OUT/1.12-allow-expect-by-lint.txt"
git grep -n 'allow_attributes' -- Cargo.toml clippy.toml '*.rs' > "$OUT/1.12-allow-attributes-lints.txt"
count 1.12 "allow_attributes or allow_attributes_without_reason settings" "$(lines "$OUT/1.12-allow-attributes-lints.txt")"
# Comment lines of the workflows are left out.
git grep -nE 'cargo (clippy|build|test|nextest|fmt|deny|audit|mutants|fuzz)|-D warnings|CARGO_BUILD_WARNINGS|RUSTFLAGS|--locked|RUST_RELEASE|rustup|toolchain' -- .github/workflows \
  | grep -vE '^[^:]+:[0-9]+: *#' > "$OUT/1.12-ci-commands.txt"
count 1.12 "CI workflow files" "$(git ls-files .github/workflows | grep -cE '\.ya?ml$')"
count 1.12 "CI clippy invocations" "$(grep -c 'cargo clippy' "$OUT/1.12-ci-commands.txt")"
count 1.12 "CI clippy invocations with -D warnings" "$(grep 'cargo clippy' "$OUT/1.12-ci-commands.txt" | grep -c -- '-D warnings')"
count 1.12 "CI lines with CARGO_BUILD_WARNINGS" "$(grep -c 'CARGO_BUILD_WARNINGS' "$OUT/1.12-ci-commands.txt")"
count 1.12 "CI cargo invocations" "$(grep -cE 'cargo (clippy|build|test|nextest|deny|audit)' "$OUT/1.12-ci-commands.txt")"
count 1.12 "CI cargo invocations without --locked" "$(grep -E 'cargo (clippy|build|test|nextest)' "$OUT/1.12-ci-commands.txt" | grep -vc -- '--locked')"
grep -E 'RUST_RELEASE: ' "$OUT/1.12-ci-commands.txt" > "$OUT/1.12-ci-toolchain-pins.txt"
count 1.12 "distinct RUST_RELEASE pins in CI" "$(grep -oE 'RUST_RELEASE: "[^"]*"' "$OUT/1.12-ci-toolchain-pins.txt" | sort -u | grep -c .)"
count 1.12 "rust-toolchain or rust-toolchain.toml tracked (1 = yes)" "$(git ls-files | grep -cE '^rust-toolchain(\.toml)?$')"
count 1.12 "clippy.toml or .clippy.toml tracked (1 = yes)" "$(git ls-files | grep -cE '^\.?clippy\.toml$')"

# ---- 1.13 HTTP transport -------------------------------------------------------------------
RGA 'disable_allowed_hosts' > "$OUT/1.13-spec-pattern.txt"
count 1.13 "grep hits (spec pattern: disable_allowed_hosts), src, all lines" "$(lines "$OUT/1.13-spec-pattern.txt")"
RGA 'allowed_hosts|StreamableHttpServerConfig|allow_remote|is_loopback|bind_addresses|SocketAddr|TcpListener|127\.0\.0\.1|0\.0\.0\.0|localhost|::1|header::HOST|HOST\b|"host"|\.query\(\)|query_pairs|access_token|\?token|AUTHORIZATION|[Bb]earer|ORIGIN|"origin"' > "$OUT/1.13-http-words.txt"
count 1.13 "lines naming bind address, host or origin check, token transport, src, non-test lines" "$(code "$OUT/1.13-http-words.txt")"
grep -A1 -E '^name = "(rmcp|hyper|hyper-util|http)"$' Cargo.lock > "$OUT/1.13-lock-versions.txt"
cargo tree --locked -e features -i rmcp > "$OUT/1.13-tree-rmcp-features.txt" 2>&1
count 1.13 "cargo tree -e features -i rmcp exit status" $?

git status --porcelain --ignored > "$OUT/git-status-after.txt"
count run "git status lines that differ before and after the run (other writers in the worktree show here too)" "$(diff "$OUT/git-status-before.txt" "$OUT/git-status-after.txt" | grep -c '^[<>]')"

# Paths of this machine out of every file, so that a file can be copied into an evidence
# folder as it is: the repository becomes <repo>, the build directory <target>, the home
# directory ~.
python3 - "$OUT" "$ROOT" "$TD" "${HOME:-/nonexistent}" <<'PY'
import os, sys
out, root, target, home = sys.argv[1:5]
pairs = [(target, "<target>"), (os.path.realpath(target), "<target>"),
         (root, "<repo>"), (os.path.realpath(root), "<repo>"), (home, "~")]
for name in os.listdir(out):
    path = os.path.join(out, name)
    with open(path, "rb") as fh:
        data = fh.read()
    new = data
    for old, rep in pairs:
        if old and old != "/":
            new = new.replace(old.encode(), rep.encode())
    if new != data:
        with open(path, "wb") as fh:
            fh.write(new)
PY

# README.txt: every file of the run and what it holds. A file that is not described here
# is listed as UNDESCRIBED, so a new command cannot slip in unnamed.
python3 - "$OUT" <<'PY'
import os, sys
out = sys.argv[1]
G = "grep, `code|test <TAB> file:line:text`"
A = "grep with context, `code|test <TAB> file:line <TAB> fn <TAB> context <TAB> text`"
C = "clippy hits, `file:line:column <TAB> lint <TAB> message`"
desc = {
    "README.txt": "this file",
    "versions.txt": "commit, date, OS, and the version of every tool used",
    "counts.tsv": "one raw count per command: check <TAB> what was counted <TAB> number",
    "git-status-before.txt": "git status --porcelain --ignored before the run",
    "git-status-after.txt": "git status --porcelain --ignored after the run; the run itself writes nothing in the repository",
    "clippy-non-test.json": "cargo clippy --lib --bins with the four P1 lints, cargo's JSON messages",
    "clippy-non-test.log": "its standard error",
    "clippy-non-test.tsv": "its hits of every clippy lint, `lint <TAB> file <TAB> line <TAB> column <TAB> message`",
    "clippy-all-targets.json": "cargo clippy --all-targets with the four P1 lints, cargo's JSON messages",
    "clippy-all-targets.log": "its standard error",
    "clippy-all-targets.tsv": "its hits of every clippy lint, same columns",
    "1.1-async-regions.txt": "every async fn, async block and closure handed to spawn_blocking or thread::spawn: `code|test <TAB> kind <TAB> file:start-end <TAB> lines <TAB> name`",
    "1.1-blocking-calls.txt": A + "; filesystem, process, sleep, channel-wait, join, lock, gix and SQLite-open calls",
    "1.1-offload-sites.txt": A + "; spawn_blocking, threads, rayon, semaphores",
    "1.1-runtime-builders.txt": G + "; how the tokio runtimes are built",
    "1.1-tokio-features.txt": "the tokio line of Cargo.toml (its features)",
    "1.1-clippy-config.txt": "whether clippy.toml exists, and any disallowed-* or await-holding-* setting",
    "1.1-tree-console-subscriber.txt": "cargo tree -i console-subscriber (an error means it is not a dependency)",
    "1.2-await-holding-non-test.txt": C + "; await_holding_lock, await_holding_refcell_ref, await_holding_invalid_type, non-test (empty: no hit)",
    "1.2-await-holding-all-targets.txt": C + "; the same lints, all targets (empty: no hit)",
    "1.2-guard-helpers.txt": "functions that return a lock guard, one per line; their calls are searched as lock acquisitions",
    "1.2-lock-calls.txt": A + "; .lock() .read() .write() try_lock, Condvar waits, guard-helper calls",
    "1.2-lock-types.txt": G + "; Mutex, RwLock, Condvar, cells, lazy statics, atomics",
    "1.2-poison-policy.txt": "per non-test acquisition `file:line <TAB> call <TAB> what follows it`, then a tally",
    "1.2-poison-words.txt": G + "; PoisonError, into_inner, poison",
    "1.2-tree-parking_lot.txt": "cargo tree -i parking_lot",
    "1.2-tree-dashmap.txt": "cargo tree -i dashmap",
    "1.3-spec-pattern.txt": A + "; the spec's pattern select!|timeout(|try_join|.abort(",
    "1.3-cancellation-words.txt": A + "; cancel points, timers, cancel-unsafe calls, every .await",
    "1.4-spec-pattern.txt": A + "; the spec's pattern tokio::spawn(|spawn_blocking(|thread::spawn(",
    "1.4-lifecycle-words.txt": A + "; spawns, joins, panic hooks, signals, stdin, exits, flushes",
    "1.4-cargo-profile.txt": "profile lines of Cargo.toml (panic, overflow-checks, debug, lto)",
    "1.5-spec-pattern.txt": A + "; the spec's pattern unbounded_channel|unbounded(|mpsc::channel()|join_all|FuturesUnordered",
    "1.5-queue-words.txt": A + "; every channel constructor (turbofish too), queues, fan-out, connection limits",
    "1.6-tree-notify.txt": "cargo tree -i notify (an error means it is not a dependency)",
    "1.6-watch-words.txt": A + "; watcher, rescan, tick and nudge words",
    "1.7-deserialize-items.txt": "each type deriving Deserialize: `code|test <TAB> file:line <TAB> struct|enum <TAB> name <TAB> deny_unknown_fields yes|no <TAB> container attributes`",
    "1.7-deny-unknown-fields.txt": G + "; deny_unknown_fields",
    "1.7-serde-attributes.txt": G + "; every #[serde(...)] attribute, container and field",
    "1.7-serde-attribute-kinds.txt": "tally of the serde attribute kinds in non-test code",
    "1.7-deserialize-sites.txt": G + "; serde_json::from_*, from_value, toml parsing",
    "1.7-limit-words.txt": G + "; MAX_ names, limit, depth, schema bounds, regex constructors, too large/long/many",
    "1.7-limit-constants.txt": G + "; constants whose name holds MAX, LIMIT, CAP, BUDGET or DEPTH",
    "1.7-tool-schema-bounds.txt": "line:match of each bound in docs/contract/tools-v2.json (additionalProperties, max/min, pattern)",
    "1.8-mutants-version.txt": "cargo mutants --version",
    "1.8-mutants-list-all.txt": "cargo mutants --list, whole crate: one mutant per line, `file:line:column: description`",
    "1.8-mutants-list-all.log": "its standard error (empty: none)",
    "1.8-mutants-all-by-file.txt": "mutants per file, whole crate",
    "1.8-mutants-list.txt": "cargo mutants --list -f <each P1 module file>",
    "1.8-mutants-list.log": "its standard error (empty: none)",
    "1.8-mutants-per-file.tsv": "`file <TAB> mutants` for each P1 module file (0 for a file with no function body outside tests)",
    "1.8-mutants-skip.txt": G + "; #[mutants::skip] (empty: none)",
    "1.8-nextest-list.txt": "cargo nextest list --run-ignored all: `binary test` per line",
    "1.8-nextest-list-ignored.txt": "cargo nextest list --run-ignored only",
    "1.8-nextest-list.log": "standard error of both nextest lists (the build)",
    "1.10-fuzz-list.txt": "cargo +nightly fuzz list --fuzz-dir docs/audits/harness/2026-12-p1-fuzz: one target per line",
    "1.10-fuzz-build.log": "cargo +nightly fuzz build of the same package (its targets built under CARGO_TARGET_DIR/fuzz)",
    "1.11-iter-over-hash-type-non-test.txt": C + "; iter_over_hash_type, non-test",
    "1.11-iter-over-hash-type-all-targets.txt": C + "; iter_over_hash_type, all targets",
    "1.11-iter-over-hash-type-by-file.txt": "its non-test hits per file",
    "1.11-spec-pattern.txt": A + "; the spec's pattern read_dir|WalkDir|SystemTime::now|Utc::now|par_iter",
    "1.11-order-words.txt": G + "; hash containers, clocks, random sources, unstable sorts, .keys() and .values()",
    "1.11-goldens-tracked.txt": "tracked files named golden, snapshot, .snap, expected or recorded (empty: none)",
    "1.11-fixture-files.txt": "tracked fixture files: fixtures/, src/syntax/fixtures/, non-Rust files under tests/",
    "1.11-include-sites.txt": G + "; include_str! and include_bytes! in src and tests",
    "1.11-goldens-docs.txt": "lines of docs/ outside docs/audits/ that name the recorded answers (where the goldens are described)",
    "1.12-cargo-lints.txt": "lint, workspace and rust-version lines of Cargo.toml",
    "1.12-allow-expect.txt": G + "; #[allow( #[expect( #![allow( and cfg_attr forms, src and tests",
    "1.12-allow-expect-by-lint.txt": "tally of the allowed or expected lints",
    "1.12-allow-attributes-lints.txt": "settings of allow_attributes or allow_attributes_without_reason (empty: none)",
    "1.12-ci-commands.txt": "lines of .github/workflows naming cargo, -D warnings, --locked, the toolchain",
    "1.12-ci-toolchain-pins.txt": "the RUST_RELEASE pins of the workflows",
    "1.13-spec-pattern.txt": A + "; the spec's pattern disable_allowed_hosts",
    "1.13-http-words.txt": A + "; bind addresses, loopback, host and origin checks, token transport",
    "1.13-lock-versions.txt": "Cargo.lock versions of rmcp, hyper, hyper-util, http",
    "1.13-tree-rmcp-features.txt": "cargo tree -e features -i rmcp",
}
lines = ["Raw output of docs/audits/run-p1.sh. Nothing here is classified.",
         "Context (files from async_context.py): async-fn or async-block = written on the async",
         "runtime; offloaded = inside a closure handed to spawn_blocking or thread::spawn;",
         "sync = an ordinary function (callees are not followed).",
         "Paths: <repo> is the repository root, <target> the build directory, ~ the home directory.",
         ""]
for name in sorted(os.listdir(out)):
    lines.append(f"{name}\t{desc.get(name, 'UNDESCRIBED')}")
missing = sorted(set(desc) - set(os.listdir(out)) - {"README.txt"})
for name in missing:
    lines.append(f"{name}\tNOT WRITTEN (a command that should have run did not)")
with open(os.path.join(out, "README.txt"), "w") as fh:
    fh.write("\n".join(lines) + "\n")
undescribed = [n for n in os.listdir(out) if n not in desc]
if undescribed or missing:
    print("README.txt: undescribed " + " ".join(undescribed) + "; not written " + " ".join(missing), file=sys.stderr)
PY

echo "wrote $COUNTS"
column -t -s "$(printf '\t')" "$COUNTS"
