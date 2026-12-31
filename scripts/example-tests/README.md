# Do the examples and evaluations still pass their own tests?

The examples import one another's helpers, and the evaluations import the
examples. A change to one helper can break another folder's tests while its
own stay green. Build the portable binary and the import planner, and run
all of them from the repository root.

```sh
cargo build --locked -p exograph
cargo build --locked --manifest-path examples/import/Cargo.toml --examples
cargo test --locked --manifest-path examples/import/Cargo.toml
python3 scripts/example-tests/run.py --binary target/debug/exograph
```

The second build is `examples/import/target/debug/examples/import`, the standalone
planner that [examples/import/plan](../../examples/import/plan) starts. Three
tests of `examples/import/exposure` give its plans to the exposure report.
Without it they skip, and the runner fails their file for skips that are not
listed.

Use Linux with Git. The runs recorded here used Python 3.12. The tests are
written to need no account, model or credential. To run less, name folders
or test files after the options.

```sh
python3 scripts/example-tests/run.py --binary "$EXOGRAPH_BIN" examples/investigations eval/register_decision
```

## What runs

Every file named `test_*.py` or `*_test.py` under `examples/` and `eval/`,
each in its own process, started in the repository root. A folder that
cannot be read stops the run.

```sh
python3 -B scripts/example-tests/one.py <record> <file>
```

[one.py](one.py) loads that one file as a module and runs the tests in it
with `-v`. The import path starts with the file's folder and the repository
root, as it does under `python3 -m unittest discover -s <folder>`. No other
file is searched for tests, also not one of the same name in a package
below. For each unittest run of the file's process it writes a line to
`<record>` when the run begins and its counts when it ends. The runner keeps
the record in a temporary folder of its own, apart from the test's home.

- Each file gets an empty temporary `HOME`, which is removed afterwards.
- `EXOGRAPH`, `EXOGRAPH_BIN` and `EXOGRAPH_BINARY` hold the full path of the
  build. The test files look for it under these three names.
- Only `PATH` and `TMPDIR` are passed on, and `LANG` is `C.UTF-8`. A token,
  a live root or a model key in your environment or home does not reach a
  test, so the optional parts that need one do not start.
- This is not a sandbox. Nothing blocks the network or the files of the
  machine, and the hosted evaluations talk to servers they start on local
  addresses. A test could still read a credential kept in the checkout or
  at a fixed path.
- `--jobs` files run at a time (8, or the number of processors if lower).
  A file with no result after `--timeout` seconds (1200) fails.
- When a file ends or runs out of time, what is left of its process group is
  killed, so a server that a test started and forgot does not stay. A
  process that moved to another process group or to a session of its own is
  not found.

A file passes when it exits 0, every unittest run that began in its process
ended and passed, at least one test ran that was not skipped, and the number
of skips is the number [listed](exceptions.json) for it, which is 0 for
most. A test that skips for want of the build would otherwise pass unseen,
and so would a file whose only tests left are its listed skips. What a file
prints is shown when it fails and never read for the verdict: a report that
a test prints for a child of its own counts for nothing. A unittest run that
a test starts on its own thread is not counted either. Runs on two threads
are each counted. What a forked copy of the file's process runs is not.

A file that fails is run once more after all the others, with nothing beside
it. A file that passes its second run counts as passed and is named at the
end. Check those lines even on a green run. A second run can hide a fault
that shows only now and then.

## Known timing-sensitive files

- [eval/hosted_restart/run_test.py](../../eval/hosted_restart/run_test.py)
  can report `unknown outcome connection_lost` in
  `test_changed_evidence_and_incomplete_answers` or
  `test_standing_stream_survives_an_idle_keepalive` under load. In a local
  reproduction the server exited cleanly, but reading the standing HTTP
  stream through shutdown raised `IncompleteRead`. The evaluation still
  requires a complete stream.
- [examples/dev-memory/test_dev_memory.py](../../examples/dev-memory/test_dev_memory.py)
  previously swapped roots after server launch or copied an index while the
  server was updating it ([#1530](https://github.com/bigthonk/exograph/issues/1530)).
  The tests now swap before launch and copy after server exit. Investigate
  any further retries of this file.

## The result

One line for each run of a file as it ends, with `ok` or `FAIL` and its
seconds. Then, for each file that failed, its output (the last 60,000
characters) and its second run. The last lines give the files not run
with the reason, the counts, each file that passed only alone with its
first failure, and each file that failed twice.
When `GITHUB_STEP_SUMMARY` is set, the runner also appends those counts and
retry results to the job summary. Test output stays in the log.

| Exit | Meaning |
| --- | --- |
| 0 | Every chosen file ran and passed, at the second run if not at the first |
| 1 | At least one file failed twice. The last lines name each with the reason |
| 2 | Nothing was judged: no build at `--binary`, a mistake in the list, or no test file where you pointed |

Interrupting the run (Ctrl-C, `SIGINT`) ends the files that are running and
starts no other. A runner that is killed in another way leaves its files
running until they end.

## Files that are run another way

[exceptions.json](exceptions.json) has one entry for each such file. Every
entry says `why`. An entry for a file that does not exist, or with a field
the runner does not know, stops the run with exit 2.

| Field | Effect |
| --- | --- |
| `"args": [...]` | Run the file as the script `python3 -B <file> <args>` is, for a file that takes the build as an argument. `{binary}` stands for its path. Its unittest runs are recorded in the same way |
| `"skipped": n` | Exactly `n` skips are recorded for the file, for the reason given: a skipped test, a skipped subtest, or a class that its `setUpClass` skips, each as one. Any other number fails |
| `"run": false` | The file is not run. The reason is printed on every run |

Add a file here only when it cannot run as the others do. To drop an entry,
make the test take the build from `EXOGRAPH` and run without the missing part.

## What this does not cover

- Tests kept in files with other names, such as `eval/knowledge_at.py`,
  `eval/import_plan.py`, `eval/disagreement/controls.py` and
  `eval/launch_archive/test.mjs`.
- The tests under `scripts/`. CI runs those of `ci-scope`, `discovery`,
  `pages` and this folder in other steps, and none of the others.
- The four files with `"run": false`. Three need a staged release archive
  and one needs the `claude` and `codex` programs. Nor the skipped tests
  the list names.
- Runs that call a model or a hosted service
  ([eval/compare](../../eval/compare/README.md)). They cost money.
- Commands a README shows that no test repeats.

One test of `examples/dev-memory` needs the checkout to be a Git
repository, so a plain copy of the files fails it.

## In CI

The `examples` job of [ci.yml](../../.github/workflows/ci.yml) makes the
two debug builds and runs the command at the top. It runs on the
[full route](../ci-scope/README.md): every push to `main`, and every pull
request that changes anything outside the editorial and UI paths, which
includes `examples/`, `eval/`, `scripts/` and both Rust workspaces. It runs
all files each time, because no list says which example imports which.
**Required checks** fails when it fails. An editorial or UI pull request
skips it. The push to `main` that follows runs it. The one test file here
that reads the published pages, `eval/compare/report_test.py`, also runs in
the comparison job on every route.

On four processors of a development machine the run took 7.5 minutes with
the debug build (2026-12-29, 157 files). That is not a measurement of a CI
runner.

## Verify

```sh
python3 scripts/example-tests/test_run.py
```

The tests build small trees of passing, failing, skipping and hanging test
files and run them through the same command. They need no build. They also
hold the list to this checkout's files and the CI job to its steps.

To run one file as the runner does and see its record:

```sh
EXOGRAPH_BIN="$PWD/target/debug/exograph" \
  python3 -B scripts/example-tests/one.py /dev/stdout examples/gap-priority/test_export.py
```
