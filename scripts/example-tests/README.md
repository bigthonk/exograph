# Do the examples and evaluations still pass their own tests?

The examples import one another's helpers, and the evaluations import the
examples. A change to one helper can break another folder's tests while its
own stay green. Build the portable binary and run all of them from the
repository root.

```sh
cargo build --locked --manifest-path rattle/rust/Cargo.toml -p exograph
python3 scripts/example-tests/run.py --binary rattle/rust/target/debug/exograph
```

Use Linux with Git. The runs recorded here used Python 3.12. No account,
model or credential is used. To run less, name folders or test files after
the options.

```sh
python3 scripts/example-tests/run.py --binary "$EXOGRAPH_BIN" examples/investigations eval/register_decision
```

## What runs

Every file named `test_*.py` or `*_test.py` under `examples/` and `eval/`,
each in its own process, started in the repository root:

```sh
python3 -B -m unittest discover -v -s <folder> -p <file>
```

- Each file gets an empty temporary `HOME`, which is removed afterwards.
- `EXOGRAPH`, `EXOGRAPH_BIN` and `EXOGRAPH_BINARY` hold the full path of the
  build. The test files look for it under these three names.
- Only `PATH` and `TMPDIR` are passed on, and `LANG` is `C.UTF-8`. A token,
  a live root or a model key of yours does not reach a test, so the optional
  parts that need one do not start. Nothing blocks the network.
- `--jobs` files run at a time (8, or the number of processors if lower).
  A file with no result after `--timeout` seconds (1200) is stopped with its
  process group, and fails.

A file passes when it exits 0 and its unittest report ends in `OK`, at
least one test ran, and the number of skipped tests is the number
[listed](exceptions.json) for it, which is 0 for most. A test that skips
for want of the build would otherwise pass unseen.

A file that fails is run once more after all the others, with nothing
beside it. Some tests depend on timing and fail when the processors are
busy: with four files at a time on four processors, `examples/dev-memory`
failed in two of four runs here and `eval/hosted_restart` in one, and
both passed in the other runs and alone. A file that passes its second run
counts as passed and is named at the end. This can hide a fault that
shows only now and then, so read those lines.

## The result

One line for each run of a file as it ends, with `ok` or `FAIL` and its
seconds. Then, for each file that failed, its output (the last 60,000
characters) and its second run. The last lines give the files not run
with the reason, the counts, each file that passed only alone with its
first failure, and each file that failed twice.

| Exit | Meaning |
| --- | --- |
| 0 | Every chosen file ran and passed, at the second run if not at the first |
| 1 | At least one file failed twice. The last lines name each with the reason |
| 2 | Nothing was judged: no build at `--binary`, a mistake in the list, or no test file where you pointed |

Interrupting the run ends the files that are running.

## Files that are run another way

[exceptions.json](exceptions.json) has one entry for each such file. Every
entry says `why`. An entry for a file that does not exist, or with a field
the runner does not know, stops the run with exit 2.

| Field | Effect |
| --- | --- |
| `"args": [...]` | Run `python3 -B <file> <args>` instead, for a file that takes the build as an argument. `{binary}` stands for its path |
| `"skipped": n` | Exactly `n` tests of the file skip, for the reason given. Any other number fails |
| `"run": false` | The file is not run. The reason is printed on every run |

Add a file here only when it cannot run as the others do. To drop an entry,
make the test take the build from `EXOGRAPH` and run without the missing part.

## What this does not cover

- Tests kept in files with other names, such as `eval/knowledge_at.py`,
  `eval/import_plan.py`, `eval/disagreement/controls.py` and
  `eval/launch_archive/test.mjs`.
- The tests under `scripts/`. CI runs those of `ci-scope`, `discovery`,
  `pages` and this folder in other steps, and none of the others.
- The three files with `"run": false`. Two need a staged release archive
  and one needs the `claude` and `codex` programs. Nor the skipped tests
  the list names.
- Runs that call a model or a hosted service
  ([eval/compare](../../eval/compare/README.md)). They cost money.
- Commands a README shows that no test repeats.

One test of `examples/dev-memory` fails when the checkout itself lies under
the system's temporary folder. Use a checkout elsewhere.

## In CI

The `examples` job of [ci.yml](../../.github/workflows/ci.yml) builds the
debug binary and runs the command at the top. It runs on the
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
