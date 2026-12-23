# The proof report

`proof_report.py` records what one run of the Rattle build proved and from which sources,
so that a result quoted for a release candidate can be traced to the exact revisions of
Exograph and Rattle, and run again (issue #432). The format is
`exograph-rattle-proof-report/1`.

It reports on the Bazel module in `rattle/`: the Rust-dialect crates under `rust/crates/`
and the native crates under `rt/crates/` (`../TOOLCHAIN.md`). It runs on the Rattle
builder, on Linux or macOS, and needs only Python 3.9 or newer, git and the builder's
Bazel.

## Making a report

From `rattle/`, on sources that are committed:

```sh
python3 toolchain/proof_report.py run --out OUT/all.json        # everything: //...
python3 toolchain/proof_report.py run --out OUT/part.json --exclude //rust/crates/exo_syntax/...
python3 toolchain/proof_report.py run --out OUT/checked.json --mode checker //rt/crates/exo_hash/...
python3 toolchain/proof_report.py show OUT/all.json             # print it again; --all lists every target
```

`OUT` is a folder outside the checkout. Every run needs a file name of its own: a run
never writes over a file. The folder is the one that the path names when the run starts,
also if a link on the way to it moves during the run.

Startup options go in `--bazel` and the options of `bazel test` in `--bazel-flags`,
written with `=`, as for `rt/check.py`:

```sh
python3 toolchain/proof_report.py run --out REPORT.json \
  --bazel 'bazel --output_base=OUT' \
  --bazel-flags='--override_module=rattle=/path/to/rattle/rattle --disk_cache=CACHE'
```

`bazel query` refuses the options of a build, so it gets only the options of
`--bazel-flags` that choose modules (`--override_module`, `--override_repository`,
`--registry`, `--lockfile_mode`, `--repository_cache`, `--distdir`). The queries cannot
be given other options than the build: the plan has to be of the module that is built.

A run never writes over a file. `--out` has to name a file that does not exist: the run
makes it, and a run that finds it there ends at once with exit code 2 and leaves it
alone. So no report of an earlier run can stand at the path of a later one, and two runs
cannot write one file. A run does these steps, and writes the report before the first and
after each:

1. It notes the revision of Exograph, Bazel's version and the machine.
2. It runs the rules check, `python3 rt/check.py`. That reads the BUILD files of the
   native crates. It builds and proves nothing.
3. It asks Bazel where Rattle's folder is, and notes Rattle's revision and the digest of
   the compiler. This comes before the plan, which Rattle's macros make.
4. It asks Bazel for the plan: `bazel query 'kind(rule, //...)'` gives every target of
   the module with the attributes that decide what is proved, and a second query gives
   the targets this run asks for. It compares the plan's packages with the BUILD files
   that git knows. A last query, `kind("source file", deps(//...)) +
   buildfiles(deps(//...))`, gives the files Bazel reads: the sources, and the BUILD and
   `.bzl` files that define the packages. It is given the options that make a query
   follow every kind of dependency, so that a `.bazelrc` cannot narrow it, and its answer
   counts only if it holds the BUILD file of every package of the plan and a file of
   Rattle. These, the files at the module's root that Bazel reads by itself
   (`MODULE.bazel`, `.bazelrc`, `.bazelversion`, `.bazelignore`), and what only the rules
   check reads (`rt/check.py` itself, and every file and every link to a folder under
   `rt/crates`, links followed, a folder under every name that leads to it) are compared with the files that git tracks. git is asked without replacement objects
   (`git replace`), so a commit's name stands for that commit's own contents.
5. It runs `bazel test` on the patterns with `--build_event_json_file`, and reads each
   target's outcome from the events Bazel wrote. With `--mode checker` it runs
   `bazel run NAME.dev` for each crate instead, and reads each trial's effective options
   from that trial's events: a trial counts as a pass only with options that are all
   known to leave the checker whole. From step 4 on, every query and the build get
   `--override_module=rattle=` with the checkout of step 3 as their last option, so the
   plan, the list of inputs and the build are of the recorded checkout, whatever a
   `.bazelrc` says or the given path comes to name. After the plan Bazel is asked once
   more where Rattle is, with the options the queries had: another answer than the
   recorded checkout means that the plan is not of it, and the run is incomplete. (The
   checkout is the folder that Bazel's answer names, not the folder of a file that the
   BUILD file there may be a link to. An answer that can be read in two ways, or is not
   one line, names none.)
6. It checks that the build read the Rattle checkout of step 3: the build's own
   effective options have to name it last, and what Bazel's output base holds
   (`bazel info output_base`) must not be another.
   Then it reads both checkouts again, to see whether they changed.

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
| `source` | For `exograph` and `rattle`: `revision` (the commit), `describe` (`git describe --tags --always`) and `dirty`, the lines of `git status --porcelain` for uncommitted changes, untracked files included, and a line `hidden PATH` for each file marked assume-unchanged or skip-worktree, whose changes `git status` leaves out. `inputs_not_in_git` lists the files Bazel reads for the module's targets that the commit does not hold: a source, BUILD or `.bzl` file that git ignores, a link that leaves the checkout, or an untracked link to a tracked file (the path is followed part by part as the system follows it, and every link on the way has to be tracked and stay in the checkout); for Exograph also `rt/check.py` and every file and link to a folder under `rt/crates`, links followed, which the rules check reads; null when that could not be found out (a folder there that cannot be read, or one that a mount puts inside itself, say), or when Bazel's list lacks the BUILD file of a package of the plan or has no file of Rattle. The compiler, `build/rattle` by that name, is not listed there: its digest is recorded. git is run without the caller's `GIT_*` variables, so that `GIT_DIR` cannot point it at another repository. For `rattle` also `compiler_sha256`, the SHA-256 of `build/rattle`, the bootstrapped compiler that Bazel copies. Null where it could not be found out. All of this is read before Bazel starts and again at the end, and `changed_during_run` says whether the two differ. For `rattle` also `confirmed_by_build`: `true` when the build's effective options name the checkout these revisions are of last (`--override_module=rattle=...`, which the tool itself gives), and the checkout that Bazel's output base holds for the module `rattle` after the build is not another; `false` when either names another or the options do not name it; null when the options are not known (in a checker run, those of every trial that started count, an interrupted one included). AnTT is in Rattle's checkout, so Rattle's revision covers it. Bazel's own `bazel-*` links and `MODULE.bazel.lock` in `rattle/`, and the report file with its temporary files, do not count as changes |
| `tools` | `bazel`, from `bazel --version`, and `bazelversion_file`, what `.bazelversion` asks for |
| `host` | `system`, `machine` (the architecture) and `avx2`, which Rattle needs. No host name: a report is meant to be published |
| `rules_check` | Whether `rt/check.py` `ran`, its `exit` code, its `summary` line and the `problems` it printed |
| `plan` | `ok` when Bazel listed the module's targets with their proof attributes, else the `error`. When only attributes are missing, the targets are still listed, with proof settings that are null. `build_files_not_in_plan` lists the packages that git knows a BUILD file of and that have no target in the plan, as happens with `.bazelignore`; null outside a checkout. `targets` is how many it listed and `labels_sha256` the SHA-256 of their sorted labels, one to a line: a report whose `targets` are not those is `incomplete`. `not_expanded` lists targets the plan asks for that Bazel did not take up |
| `build` | Whether Bazel `ran`, its `exit` code and `exit_name`, the `command`, the `bazel_version` that answered, the effective `options` (those of `.bazelrc` included; null when the events do not give them), `actions` (`executed`, and Bazel's counts by runner, such as disk cache hits, which overlap and are not parts of that number), `events_exit`, the exit code that Bazel's build events give, and `stream_complete`: whether the build events have their start, their options, the expansion of the patterns, an exit code and their last message, with no broken line and with every event that another event announced, of the kinds this tool reads (the start, the options, the patterns, a target's configuration and completion, a test's attempts and summary, the finish and the metrics). There has to be one set of options, which holds the `--build_event_json_file` option of this very run and no other. An `error` when Bazel could not be started. In a checker run only `ran`, which is false, the `command` of the trials and their effective `options`, those of a `.bazelrc` included, from each trial's own build events (null as soon as one trial did not give them) |
| `verdict` | `result` and the `reasons` for it, as sentences |
| `targets` | One entry per target, below |

What names the machine is rewritten in the options, the commands and Bazel's messages:
the module's folder is `$MODULE`, Rattle's is `$RATTLE`, the home folder, and anybody
else's where a path starts with `/home` or `/Users`, is `~`, a URL (of a remote cache,
say) is `$URL` and an IPv4 address is `$ADDRESS`. Nothing else is looked for: read a report before publishing
it if the builder's options or paths name something else.

Each entry of `targets`:

| Field | What it says |
|---|---|
| `label` | The Bazel label |
| `rule` | Its rule class, as Bazel names it (`_library`, `_binary`, `_crate_test`, `filegroup`) |
| `role` | By the rule class, not by the proof attributes. `crate`: a `rattle_library` or `rattle_binary` (`_library`, `_binary`), a program with foreign code and `axioms` (`_conditional_binary`), or a program that no verdict covers (`_hosted_binary`: a `rattle_join`, or foreign code with `proved = False`), which counts as proving off. `harness`: a test's executable, which `rattle_test` makes: a program that a test names as its harness, that program with its tests (`NAME.tests`), the crate that one with foreign code is made of (`NAME.crate`), or what this macro made. `test`: a test target. `other`: anything else, such as the `NAME_files` group of a crate, or the `NAME.shims` and `NAME.imports` steps of a program with foreign code, which have a crate's attributes and prove nothing. A rule class the tool does not know is `other` too, and an exception |
| `requested` | Whether this run asked Bazel for it |
| `left_out` | Why it was not requested: `outside the requested targets`, or `tagged manual, which a wildcard skips` |
| `planned` | `false` for a target that Bazel built though the plan lacks it. Absent otherwise |
| `proving` | For a crate or harness, from the rule's attributes: `proved`; `unproved_modules`, the modules its theorem leaves out (`unproved`); `unproved_test_modules`, those that only its tests have (`unproved_tests`); `proves_on_build`; `axioms`, what its proofs may assume (a logical axiom such as `Prim.Axiom.lem`, or the contracts of foreign code); `processor`, empty unless the theorem holds only for one processor (`x86-64-v4+...`); `sliced`, true for a crate whose own theorem only says that its types check, because a program's verdict proves what it reaches of it; and `needs_type_depth`, -1 unless the theorem is proved from one `max_type_depth` up. For a program with foreign code these are also those of the crate it is made of (`NAME.crate`), whose proof it is. Null when an attribute could not be read (one that a `select()` sets has no value in a query), or the crate's `NAME.tests` is not in the plan |
| `harnesses` | For a `rattle_test`: the labels of its harness and its IO harness. For the test to count as run on proved harnesses they have to be two `_binary` targets of the report with the role `harness`. The harnesses of a test with foreign code are `_conditional_binary` or `_hosted_binary` programs: they are harnesses by role, and such a test never counts as run on fully proved harnesses. Absent for a test of another rule, which has none |
| `harness_proving` | For a `rattle_test`: whether the rules of all its harnesses have proving fully on (`proved`, `proves_on_build`, no module left out, no axiom, no processor, not sliced, no type depth). This is a setting, like `proving`. Whether the harnesses were built is the `build` of their own entries |
| `build` | `built`, `failed` or `not run` |
| `build_detail` | Why, when Bazel said: the failure, or the reason it dropped the target |
| `test` | For a test: `passed`, `failed` or `not run` |
| `test_status` | Bazel's own word for it, from the test's summary (`PASSED`, `FAILED`, `TIMEOUT`, `FLAKY`, `FAILED_TO_BUILD`), or from a failed attempt when no summary came. It is the word of the configuration that gives the test its outcome, and absent when the test is `not run` for want of a result. A pass needs a summary and an attempt behind it, in every configuration the test was built in; a test that lost an attempt that Bazel announced is `not run`. Anything but `PASSED` is `failed` here, a flaky pass too |
| `test_cached` | `true` when the test passed and Bazel took that result from its cache instead of running it, in every configuration and for every run of it. Absent otherwise |
| `checks` | In a checker run, for a crate: each `NAME.dev` trial with `passed`, `failed` or `not run`. A trial that ended well is `passed` only if its own build events give its options and all of them are known to leave the checker whole; otherwise it is `not run`. Empty for a crate with proving off, which has no checker |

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
| `all clear` | 0 | The run finished. It asked for all of `//...` and left nothing out. The rules check passed. Bazel ended with exit code 0, its build events are whole and give the same exit code, and it used no option but the known ones (below). Every target of the plan was built, is of a rule class the tool knows, and has proving on, no module left unproved, no axiom, no processor, no slicing and no type depth, and every test passed on harnesses with proving on. Every BUILD file that git knows is in the plan. Both checkouts were at a known commit with no uncommitted change at the start and at the end, Bazel reads no file of theirs that git does not track, the compiler was found, and the build read the Rattle checkout that the report names |
| `failed` | 1 | The run finished and a target failed to build, a test failed, the rules check failed, or Bazel ended with another exit code |
| `incomplete` | 3 | The run was interrupted or never ended; or a target that was asked for has no result; or the rules check did not run; or Bazel could not list the targets or their proof attributes, or listed them from another Rattle checkout than the one recorded, or was killed; or the build events are not whole, or contradict Bazel's exit code; or the report's targets are not the ones its plan listed, or one has a role that its rule class does not give; or a checker run ran no check, or ran with an option that is not known to leave it whole |
| `passed with exceptions` | 4 | The run finished and nothing failed or is missing, but something keeps it from `all clear`. Each exception is a reason |
| `checked only` | 5 | A checker run in which at least one trial ran and every trial passed. Nothing was built, proved or tested |

Exit code 2 is for a file that is no report: another format, unreadable, empty (a run
that could not write its first report leaves the file it made empty), or changed since it
was written. `run` ends with exit code 2 when the file that `--out` names exists.

No report of a partial run is `all clear`. An interrupted run is `incomplete` whatever had
passed by then, and so is a run that was killed: the file it leaves is the last one it
wrote, with `state` `running`. The report is written before Bazel starts, with every
target `not run`; again once Bazel has ended and its events are read; and in a checker
run after every trial. A run that is killed between two of these writes leaves the
earlier one, so its file may lack outcomes that Bazel had reached. The first write
comes first, before the run reads a file or starts a program. A signal
counts as an interruption until the last look at the sources has ended; one that comes
while the last report is being written waits for it, and the file says `finished`, which
is then true. If the build events lack
their last message, their options or the expansion of the patterns, the run is
`incomplete` even when every target has a result. The verdict is worked out from the
report's contents each time it is read, and a file whose stored verdict differs is
refused.

The exceptions are: targets left out; patterns other than `//...`; a crate or harness
with proving off, with modules or test modules left unproved, with axioms, for one
processor, sliced, from one type depth up, or whose proofs a build does not check; a program that no verdict covers; a
target of a rule class the tool does not know; a test on a harness whose proving is not
fully on; a BUILD file that is not in Bazel's plan; uncommitted or hidden changes, or an
unknown revision, of either checkout, or one that changed while the run went on; a file
that the build reads and git does not track; a compiler that was not found; a build that read another Rattle
checkout than the one recorded, or of which that could not be confirmed; a Bazel version
that is unknown or differs from `.bazelversion`; a run that has no test among its targets
(Bazel's exit code 4); and any Bazel option that is not known to leave the build and the
tests whole.

The known options are those of `rattle/.bazelrc` and those that say where caches are, how
much of the machine to use and what to print: `--keep_going`, `--test_output`,
`--test_timeout`, `--cache_test_results`, `--disk_cache` and its garbage collection,
`--repository_cache`, `--local_resources`, `--jobs`, `--override_module=rattle=...` and a
few more (`KNOWN_OPTIONS` in `proof_report.py`). Every other option is an exception, and
the verdict names it: `--test_filter`, `--output_groups` and `--norun_validations` leave
work out, `--run_under` puts a wrapper in front of each test that need not run it,
`--deleted_packages` hides packages from the plan and the build alike, and an option this
list has never heard of may do any of that. To use another option for release evidence,
add it to the list with the reason it is harmless.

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
crate, not for all of Exograph. What the report shows for the crates below it is in their
own entries: a dependency with `proves_on_build` off, say, has its own exception.

## What a report cannot show

A report is a record that a careful builder makes, not a proof against the builder.

- The sources are read before Bazel starts and after it ends. A file that is changed and
  put back in between, while Bazel reads it, goes unseen. Make a release report from a
  checkout that nothing else writes to.
- Only the files of the module and of Rattle's checkout are compared with git. What
  Bazel fetches or generates in other repositories (rules_rust, Bazel's own tools, what
  Rattle's module extensions make from its checkout) is not compared with anything.
- The build is told to read the recorded Rattle checkout, and its effective options
  have to say so. The output base is looked at too, after the build: another Bazel
  client that uses the same output base with other options at that moment can make a
  run say `false` there that read the right checkout. Give a release run an output
  base of its own.
- A program with `proves_on_build` off is cited as `built, not proved`, like a library,
  although Rattle's rules still need the program's own verdict to link it: the report
  says less than the build did there, not more.
- `proved` for a harness says that its build checked the proofs it has. The IO harness
  of a crate without `io` tests has an empty theorem and an empty executable (Rattle's
  `is_io_harness`), so there it says little. Cite the crate and the test: `cite` gives a
  harness's `role` and says this next to its evidence.
- An interruption that arrives just as a checker trial or the rules check ends by
  itself can leave that step as `not run` although it had a result. The run is
  `interrupted` and `incomplete` either way.
- A test that its source marks as ignored is skipped by Rattle's test runner, and the
  test target still passes. The report has the target's outcome, not a list of its tests.
- The rule classes and options the tool knows are lists in `proof_report.py`, made from
  Rattle's `bazel/rules.bzl` at the revision of the recorded runs. A later Rattle with a
  new rule class makes runs "passed with exceptions" until the list is brought up to date.
- The `id` shows a file that was cut short or edited by accident. Anyone who can write the
  file can also work out a new `id`. It is no signature.
- The compiler is named by the digest of `build/rattle` in the Rattle checkout that the
  build read. That Bazel ran those bytes rests on Rattle's rules, which copy that file.
- What building a target proves rests on Rattle's rules too (`bazel/rules.bzl` and
  `bazel/proofs.bzl` in Rattle): building `NAME` checks the proofs of `NAME` and of
  `NAME.tests`, and a binary's checks are validation actions, which is why
  `--norun_validations` is an exception. The report records the rule attributes those
  rules read. It does not check the rules.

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
| `proved` | A crate or harness with proving on, built in a proved build, whose theorem is whole: no module of the crate left out, no axiom, no processor, no type depth. (Modules that only its tests have, `unproved_test_modules`, are no part of that theorem) | yes |
| `proved, with limits` | The same, where the rule leaves modules out (`unproved`), lists `axioms`, or names a `processor` or a type depth: the proof is of the other modules, holds if the axioms do, or holds on that processor or from that depth up | yes, with the limits named |
| `tests passed` | A test that passed. If it has harnesses, each of them is `proved` in this same report | yes |
| `tests passed, harness unproved` | A test that passed on a harness that this report does not show as `proved`: built without proofs or proved with limits, or not among the report's built targets | yes, as a test only |
| `built` | A target of another kind that was built | yes |
| `built, not proved` | A crate or harness that was built with proving off, a program that no verdict covers, or a sliced crate | no |
| `checked only` | A crate whose checker trials passed in a checker run | no |
| `unclear` | It was built, or its tests passed, but the report cannot say of what exactly: a checkout had uncommitted changes, an unknown revision or changed during the run, the build reads a file that git does not track, the Rattle checkout was not confirmed, the run's options are unknown or one of them is not known to leave the build and the tests whole, the plan lacks the target, or the plan as a whole is not good (Bazel could not list the targets or their proof settings, or listed them from another Rattle checkout than the one recorded) | no |
| `failed` | It failed to build, or its tests failed | no |
| `not run` | It has no result: left out, or the run did not reach it | no |
| `not in the report` | The report has no such target | no |

`cite` exits 0 only when every label is backed. With `--json` each citation also carries
the target's `unproved_modules`, `unproved_test_modules`, `axioms`, `processor`, `sliced`
and `needs_type_depth`, so that a row can say what a proof leaves out or assumes, and the output has `source_problems`: the reasons,
if any, why the sources are not exactly the revisions named, with the uncommitted changes
of both checkouts. The evidence is that of one target in one run: a target that was built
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

Both were made on 2026-12-23 at Exograph `788d99e40493c047ff8852e2410fc41aef43e67b` and
Rattle `3237c1496bb7566637d2bacf51c67d8c984d4e56`, with Bazel 9.3.1 on x86-64 Linux and the
compiler `f33002fbf311d44a0c1d4df229dbcbed5bdb06e401a992fb12f615fdc35747e0`, by

```sh
python3 toolchain/proof_report.py run --out REPORT.json \
  --bazel 'bazel --output_base=OUT --host_jvm_args=-Xmx4g' \
  --bazel-flags='--override_module=rattle=RATTLE --disk_cache=CACHE --experimental_disk_cache_gc_max_size=100G --local_resources=cpu=8 --local_resources=memory=16384 --nocache_test_results'
```

The interrupted run came first, after a `bazel clean`. The complete run followed it, so
Bazel still had what the first had built. `--nocache_test_results` makes Bazel run every
test instead of taking results from its cache. `build.actions` shows how
many actions were hits in the disk cache and how many ran in the sandbox. It counts
actions of every kind and does not say which of them were proofs.

| | `complete` | `interrupted` |
|---|---|---|
| Verdict | `passed with exceptions` | `incomplete` |
| Exit code of `run` | 4 | 3 |
| Bazel's exit code | 0 | 8 |
| Targets built | 522 of 522 | 343 of 522; 179 `not run` |
| Tests | 74 `passed` | 2 `passed`, 72 `not run` |

The complete run is not all clear for the reasons given above: eight harnesses with proving
off and four crates that leave test modules unproved. The interrupted run was stopped
a few seconds in, when 2 tests had passed and 179 targets were still unbuilt: the disk
cache held most of what Bazel had to build, and a busier machine gets less far.
Every target Bazel had not finished is in it as `not run`, and what had finished
keeps its result:

```console
$ python3 toolchain/proof_report.py cite toolchain/runs/interrupted.json //rust/crates/exo_bignum:exo_bignum //rust/crates/exograph:exograph
report sha256:0724ac402869fc385250cd644f6b542dcf6cbbfcf2ddf0637ef0dbebacccbdcc (interrupted, incomplete)
exograph 788d99e40493c047ff8852e2410fc41aef43e67b, rattle 3237c1496bb7566637d2bacf51c67d8c984d4e56
//rust/crates/exo_bignum:exo_bignum: proved
//rust/crates/exograph:exograph: not run
```

That commit is the one before these versions of the files were added: it holds the tool
that made them and earlier recordings, not these. A later commit that changes only
`toolchain/` or documents leaves the crates as they were.

## Tests

```sh
python3 rattle/toolchain/proof_report_test.py
```

The tests need no Bazel and no Rattle. They build a small module in a temporary git
checkout and put a stand-in in Bazel's place, which writes the build events that Bazel
9.3.1 writes and can hang until it is interrupted or killed. `testdata/` holds what the
real Bazel printed for one crate of this module, the query's rules whole and the events
cut down, and the tests read both, so the stand-in's shapes are checked against the real
ones. `proof_report_test.py` also compares the figures in this document with the two
recorded runs. They cover a complete run, a
failing one, runs interrupted with SIGINT and SIGTERM, a run killed with SIGKILL, a Bazel
that dies in the middle of its events or leaves out their options, a query that leaves
out the proof attributes, a build that read another Rattle checkout, a second run on the
same file, a first report that cannot be written, a signal during the last look at the sources and one while the last report is
written, and some ninety ways of weakening a
complete report, none of which may leave it all clear. That list is not every way: it
grows when a new one is found.
