# Fuzz targets of audit P1, check 1.10

A cargo-fuzz package of its own (an empty `[workspace]` table and its own `Cargo.lock`),
so the exograph workspace gains no dependency. `Cargo.toml` lists the five targets and
what each calls; `dict/` holds the dictionaries of run B; the original SQLite implementation’s historical runs are
recorded in `../../2026-12-p1-evidence/10a-fuzz-runs.txt` and `10b-fuzz-runs.txt`.

## The corpus

The minimised corpus (5,673 small files under `corpus/<target>/`) is committed as one
archive, `corpus.tar.xz`, not as files. Unpack it in this directory before running
cargo fuzz. The portable targets use the same input format. Their session fixtures read the portable workspace directly. The tool arguments fixture uses Git to create a local test mirror.

```sh
cd docs/audits/harness/2026-12-p1-fuzz
tar -xJf corpus.tar.xz        # writes corpus/frontmatter, corpus/note, ...
```

After a run that adds inputs, pack it again from the same directory and delete the
unpacked files:

```sh
tar -cf - corpus | xz -9 > corpus.tar.xz
rm -r corpus
```

## Running

From the repository root, with a nightly toolchain and `cargo install --locked cargo-fuzz`,
and a target directory outside the repository:

```sh
cargo +nightly fuzz build --fuzz-dir docs/audits/harness/2026-12-p1-fuzz \
  --target-dir /path/outside/the/repository/fuzz-target
cargo +nightly fuzz run --fuzz-dir docs/audits/harness/2026-12-p1-fuzz \
  --target-dir /path/outside/the/repository/fuzz-target <target> \
  docs/audits/harness/2026-12-p1-fuzz/corpus/<target> -- -max_total_time=600 -timeout=10
```

A crash input is written under `artifacts/<target>/`; the runs of this audit wrote none.
