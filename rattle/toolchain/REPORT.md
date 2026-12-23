# The proof report

`proof_report.py` records what one run of the Rattle build proved and from which sources,
so that a result quoted for a release candidate can be traced to the exact revisions of
Exograph and Rattle, and run again (issue #432). The format is
`exograph-rattle-proof-report/1`.

It reports on the Bazel module in `rattle/`: the Rust-dialect crates under `rust/crates/`
and the native crates under `rt/crates/` (`../TOOLCHAIN.md`). It runs on the Rattle
builder and needs only Python 3, git and the builder's Bazel.

## Making a report

From `rattle/`, on sources that are committed:

```sh
python3 toolchain/proof_report.py run --out REPORT.json        # everything: //...
python3 toolchain/proof_report.py run --out REPORT.json --exclude //rust/crates/exo_syntax/... 
python3 toolchain/proof_report.py run --out REPORT.json --mode checker //rt/crates/exo_hash/...
python3 toolchain/proof_report.py show REPORT.json             # print it again; --all lists every target
```

Startup options go in `--bazel` and the options of `bazel test` in `--bazel-flags`,
written with `=`, as for `rt/check.py`:

```sh
python3 toolchain/proof_report.py run --out REPORT.json \
  --bazel 'bazel --output_base=OUT' \
  --bazel-flags='--override_module=rattle=/path/to/rattle/rattle --disk_cache=CACHE'
```

`bazel query` refuses the options of a build, so it gets only the options of
`--bazel-flags` that choose modules (`--override_module`, `--override_repository`,
`--registry`, `--lockfile_mode`, `--repository_cache`, `--distdir`). `--query-flags`
replaces that choice.

A run does these steps, and writes the report after each:

1. It notes the revision of Exograph, Bazel's version and the machine.
2. It runs the rules check, `python3 rt/check.py`. That reads the BUILD files of the
   native crates. It builds and proves nothing.
3. It asks Bazel for the plan: `bazel query 'kind(rule, //...)'` gives every target of
   the module with the attributes that decide what is proved, and a second query gives
   the targets this run asks for. A third finds Rattle's folder, for its revision and
   the digest of the compiler.
4. It runs `bazel test` on the patterns with `--build_event_json_file`, and reads each
   target's outcome from the events Bazel wrote. With `--mode checker` it runs
   `bazel run NAME.dev` for each crate instead.

It never runs cargo.

## What a report holds

| Field | What it says |
|---|---|
| `schema` | `exograph-rattle-proof-report/1` |
| `id` | `sha256:` and the SHA-256 of the report's other fields as canonical JSON (sorted keys, no spaces). It names the report, and shows a file that was edited or cut short. It is no signature |
| `state` | `running` from the first write until the run ends, then `finished` or `interrupted`. A report still `running` is one whose run was killed, or has not ended yet |
| `mode` | `proved`: the proved build and the tests ran (`bazel test`). `checker`: only the `NAME.dev` trials ran, which give no verdict |
| `started`, `ended` | UTC times. `ended` is null while `running` |
| `scope` | `patterns` asked for (`//...` unless given) and the patterns of `--exclude` |
| `source` | For `exograph` and `rattle`: `revision` (the commit), `describe` (`git describe --tags --always`) and `dirty`, the lines of `git status --porcelain` for uncommitted changes, untracked files included. For `rattle` also `compiler_sha256`, the SHA-256 of `build/rattle`, the bootstrapped compiler that Bazel copies. Null where it could not be found out. All of this is read before Bazel starts and again at the end, and `changed_during_run` says whether the two differ. AnTT is in Rattle's checkout, so Rattle's revision covers it. Bazel's own `bazel-*` links and `MODULE.bazel.lock` in `rattle/`, and the report file, do not count as changes |
| `tools` | `bazel`, from `bazel --version`, and `bazelversion_file`, what `.bazelversion` asks for |
| `host` | `system`, `machine` (the architecture) and `avx2`, which Rattle needs. No host name: a report is meant to be published |
| `rules_check` | Whether `rt/check.py` `ran`, its `exit` code, its `summary` line and the `problems` it printed |
| `plan` | `ok` when Bazel listed the module's targets, else the `error`. `not_expanded` lists targets the plan asks for that Bazel did not take up |
| `build` | Whether Bazel `ran`, its `exit` code and `exit_name`, the `command`, the `bazel_version` that answered, the effective `options` (those of `.bazelrc` included), `actions` (how many there were, and how many of them were disk cache hits), and `stream_complete`: whether the build events reached their end |
| `verdict` | `result` and the `reasons` for it, as sentences |
| `targets` | One entry per target, below |

Paths of the machine are rewritten: the module's folder is `$MODULE`, Rattle's is
`$RATTLE` and the home folder is `~`.

Each entry of `targets`:

| Field | What it says |
|---|---|
| `label` | The Bazel label |
| `rule` | Its rule class, as Bazel names it (`_library`, `_binary`, `_crate_test`, `filegroup`) |
| `role` | `crate`: a `rattle_library` or `rattle_binary`. `harness`: a test's executable, which `rattle_test` makes. `test`: a test target. `other`: anything else, such as the `NAME_files` group of a crate |
| `requested` | Whether this run asked Bazel for it |
| `left_out` | Why it was not requested: `outside the requested targets`, or `tagged manual, which a wildcard skips` |
| `planned` | `false` for a target that Bazel built though the plan lacks it. Absent otherwise |
| `proving` | For a crate or harness, from the rule's attributes: `proved`; `unproved_modules`, the modules its theorem leaves out (`unproved`); `unproved_test_modules`, those that only its tests have (`unproved_tests`); and `proves_on_build` |
| `harness_proved` | For a `rattle_test`: whether both of its harnesses are proved. `false` where it says `proved = False`. Absent for a test of another rule, which has no harness |
| `build` | `built`, `failed` or `not run` |
| `build_detail` | Why, when Bazel said: the failure, or the reason it dropped the target |
| `test` | For a test: `passed`, `failed` or `not run` |
| `test_status` | Bazel's own word for it (`PASSED`, `FAILED`, `TIMEOUT`, `FLAKY`, `FAILED_TO_BUILD`). Anything but `PASSED` is `failed` here, a flaky pass too |
| `test_cached` | `true` when Bazel took the test's result from its cache instead of running it. Absent otherwise |
| `checks` | In a checker run, for a crate: each `NAME.dev` trial with `passed`, `failed` or `not run`. Empty for a crate with proving off, which has no checker |

The targets are every rule of the module but two kinds that Rattle's macros derive from a
crate and tag `manual`. `NAME.tests` is the crate with its tests: building `NAME` proves
it, and the modules it leaves unproved are on `NAME` as `unproved_test_modules`.
`NAME.dev` is the checker. Either is listed when a run asks for it by name. Any other
target tagged `manual` is listed as left out, since `//...` skips it.

A target starts as `not run` and stays so until Bazel reports on it. So a target is never
missing from a report because nothing happened to it.

## The verdict

`show` and `run` print the verdict first and exit with its code.

| `result` | Exit code | When |
|---|---|---|
| `all clear` | 0 | The run finished. It asked for all of `//...` and left nothing out. The rules check passed. Bazel ended with exit code 0 and its build events are complete. Every target was built, with proving on and no module left unproved, and every test passed on a proved harness. Both checkouts were at a known commit with no uncommitted change, and the compiler was found |
| `failed` | 1 | The run finished and a target failed to build, a test failed, the rules check failed, or Bazel ended with another exit code |
| `incomplete` | 3 | The run was interrupted or never ended; or a target that was asked for has no result; or Bazel could not list the targets; or the build events stop early |
| `passed with exceptions` | 4 | The run finished and nothing failed or is missing, but something keeps it from `all clear`. Each exception is a reason |
| `checked only` | 5 | A checker run in which every trial passed. Nothing was built, proved or tested |

Exit code 2 is for a file that is no report: another format, unreadable, or changed
since it was written.

No report of a partial run is `all clear`. An interrupted run is `incomplete` whatever had
passed by then, and so is a run that was killed: the file it leaves is the one written
before Bazel started, with `state` `running` and every target `not run`. If the build
events stop before their last message, the run is `incomplete` even when every target has
a result. The verdict is worked out from the report's contents each time it is read, and
a file whose stored verdict differs is refused.

The exceptions are: targets left out; patterns other than `//...`; a crate or harness
with proving off, with modules or test modules left unproved, or whose proofs a build
does not check; a test on a harness that is not proved; uncommitted changes, or an
unknown revision, of either checkout, or one that changed while the run went on; a
compiler that was not found; a Bazel version that
is unknown or differs from `.bazelversion`; and Bazel options that leave part of the
build or of the tests out (`--output_groups`, `--test_filter`, `--build_tests_only`,
`--norun_validations` and the like).

On 2026-12-23 the whole module passes with exceptions, not all clear: four dialect crates
(`exo_config`, `exo_graph`, `exo_notes`, `exo_syntax`) leave their test modules unproved
and run their tests on harnesses that are not proved. The report names them.

## The proved build, the checker and the rules check

Three things are called a check here, and a report says which of them ran:

- **The proved build** (`mode` `proved`) is `bazel test`. It compiles and proves each
  crate, links the test harnesses and runs the tests. Only this gives a verdict.
- **The checker** (`mode` `checker`) is `bazel run NAME.dev`, the trial that rechecks a
  crate while it is edited. Rattle says of it: "Only a build checks the rest, and gives a
  verdict." A checker run can end `checked only`, never `all clear`, and `cite` backs no
  claim with it.
- **The rules check** (`rules_check`) is `rt/check.py`. It reads the native crates' BUILD
  files and notes. A run always starts with it, and it proves nothing.

## What is not in a report

**Ordinary Cargo CI is kept apart.** `.github/workflows/ci.yml` builds and tests with
cargo, and #6 and #351 are about bringing the rewrite in `rattle/rust/` into that CI and
into releases. None of that is in a proof report, and this tool does not run cargo. The
two answer different questions. A proved build of a native crate says nothing about the
program cargo builds from the dialect crates, and a cargo test proves nothing. A release
candidate needs both results, each from its own source: CI for the Cargo build, and a
report made at the candidate's commit for the proofs.

A report is about targets, one at a time. A crate that built proved is evidence for that
crate and the crates below it, not for all of Exograph.

## The assurance table

The table of memory guarantees under `rattle/assurance/` (#434) links each product claim
to its evidence. A row that rests on a Rattle proof or on a Rattle test cites a report
and a target, by the report's `id` and the target's `label`:

```sh
python3 toolchain/proof_report.py cite REPORT.json //rt/crates/exo_notes_gate:exo_notes_gate_rt
python3 toolchain/proof_report.py cite --json REPORT.json LABEL...
```

It prints the report's `id`, `state` and verdict, both revisions, and for each label its
evidence:

| Evidence | Meaning | Backs a citation |
|---|---|---|
| `proved` | A crate or harness with proving on, built in a proved build | yes |
| `tests passed` | A test that passed, on a proved harness if it has one | yes |
| `tests passed, harness unproved` | A test that passed on a harness built without proofs | yes, as a test only |
| `built` | A target of another kind that was built | yes |
| `built, not proved` | A crate or harness that was built with proving off | no |
| `checked only` | A crate whose checker trials passed in a checker run | no |
| `unclear` | The run used an option that leaves part of the build or the tests out | no |
| `failed` | It failed to build, or its tests failed | no |
| `not run` | It has no result: left out, or the run did not reach it | no |
| `not in the report` | The report has no such target | no |

`cite` exits 0 only when every label is backed. With `--json` each citation also carries
the target's `unproved_modules` and `unproved_test_modules`, so that a row can say what a
proof leaves out. The evidence is that of one target in one run: a target that was built
before an interruption is `proved`, and the output says that the run was `interrupted`.
A Cargo test is not in a report, so it cannot be cited from one.

`rattle/assurance/` does not exist yet. Its generator should take the three things a row
needs from `cite --json`: `report`, the revisions (`exograph`, `rattle`,
`compiler_sha256`), and the citation's `evidence`.

## Two recorded runs

`runs/` holds two reports of this module from the builder, with the text `show` prints for
each. `proof_report_test.py` loads both and compares the text.

- `runs/complete.json`, `runs/complete.txt`: a complete run of `//...`.
- `runs/interrupted.json`, `runs/interrupted.txt`: the same command, interrupted with
  Ctrl-C (SIGINT) while Bazel was building.

Both were made on 2026-12-23 at Exograph `f0f950705217c9c139039f0f3c3f8cc15cbae2ac` and
Rattle `3237c1496bb7566637d2bacf51c67d8c984d4e56`, with Bazel 9.3.1 on x86-64 Linux, by

```sh
python3 toolchain/proof_report.py run --out REPORT.json \
  --bazel 'bazel --output_base=OUT' \
  --bazel-flags='--override_module=rattle=RATTLE --disk_cache=CACHE --experimental_disk_cache_gc_max_size=100G --local_resources=cpu=8 --local_resources=memory=16384 --nocache_test_results'
```

The interrupted run came first, after a `bazel clean`. The complete run followed it, so
Bazel still had what the first had built. `--nocache_test_results` makes Bazel run every
test instead of taking results from its cache. The proofs themselves mostly came from
the disk cache, as `build.actions` shows.

| | `complete` | `interrupted` |
|---|---|---|
| Verdict | `passed with exceptions` | `incomplete` |
| Exit code of `run` | 4 | 3 |
| Bazel's exit code | 0 | 8 |
| Targets built | 522 of 522 | 382 of 522; 140 `not run` |
| Tests | 74 `passed` | 25 `passed`, 49 `not run` |

The complete run is not all clear for the reasons given above: eight harnesses with proving
off and four crates that leave test modules unproved. The interrupted run was stopped 54
seconds in, when 25 tests had passed. Every target Bazel had not finished is in it as
`not run`, and what had finished keeps its result:

```console
$ python3 toolchain/proof_report.py cite toolchain/runs/interrupted.json //rt/crates/exo_hash:exo_hash_rt //rt/crates/exo_tools:exo_tools_rt
report sha256:f7faade8e6e96f9a46bf8796625a5aad37e41351d5f5cfeaeeba8f962e82c50d (interrupted, incomplete)
exograph f0f950705217c9c139039f0f3c3f8cc15cbae2ac, rattle 3237c1496bb7566637d2bacf51c67d8c984d4e56
//rt/crates/exo_hash:exo_hash_rt: proved
//rt/crates/exo_tools:exo_tools_rt: not run
```

That commit is the one before these files were added, so the reports name sources that do
not hold them. A later commit that changes only `toolchain/` or documents leaves the
crates as they were.

## Tests

```sh
python3 rattle/toolchain/proof_report_test.py
```

The tests need no Bazel and no Rattle. They build a small module in a temporary git
checkout and put a stand-in in Bazel's place, which writes the build events that Bazel
9.3.1 writes and can hang until it is interrupted or killed. They cover a complete run, a
failing one, runs interrupted with SIGINT and SIGTERM, a run killed with SIGKILL, a Bazel
that dies in the middle of its events, and every way of weakening a complete report, none
of which may leave it all clear.
