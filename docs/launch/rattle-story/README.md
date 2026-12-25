# Rust and Rattle field report

*Drafts for owner review · Nothing here is published*

| File | Use |
| --- | --- |
| [article.md](article.md) | The technical article |
| [linkedin.txt](linkedin.txt) | Plain text to paste into LinkedIn |
| [community.md](community.md) | A short version for a developer forum |
| [listing.rs](listing.rs) | The article’s example. It needs only `rustc` 1.85 or later |
| [reproduce.sh](reproduce.sh) | Six builds of the real function: as written and with each patch, under two contracts |
| [always-empty.patch](always-empty.patch), [first-match-only.patch](first-match-only.patch) | The two broken listings |
| [proof-report.json](proof-report.json) | The proved build the article cites, in the [report format](../../../rattle/toolchain/REPORT.md) |
| [story_test.py](story_test.py) | Holds the texts to their sources |

The [seven-edges story](../../stories/rattle.md) covers a decoder. This report
is about the note listing.

## Before you publish

1. **Check the release status.** The texts say that 0.1.0 is the original Rust
   program and that no release carries a native proof. On 25 December 2026,
   v0.1.0 was the only release. If this prints anything newer, find out which
   program it was built from and correct all three texts.

   ```sh
   gh release list -R bigthonk/exograph
   ```

2. **Confirm what is said in your name.** These statements are opinions or facts
   about you, and only you can vouch for them:
   - you want to challenge agents’ work with more than another agent’s opinion,
     and want Exograph to run on an Apple silicon laptop with Cargo (both are
     adapted from the [README](../../../README.md#why-rust-and-rattle));
   - the place you most want a proof is the code that decides who may see what (new
     here);
   - agents ran the experiment and prepared the first draft (true of this
     folder; keep it accurate if you rewrite the text);
   - the report is a user’s and speaks only for Exograph, not for Anthropic.
3. **Check Rattle’s status** in its
   [README](https://github.com/anthropics/rattle/blob/main/README.md). The texts
   say “research preview”, “unmaintained” and “not security audited”.
4. **Fill or drop the slots.**
   - `SLOT 571-A` in the article is an invisible comment. It has room for one
     sentence on speed after [#571](https://github.com/bigthonk/exograph/issues/571)
     publishes a measurement. The article is complete without it.
   - `{{ARTICLE_URL}}` in the two short texts is the article’s final address.
5. **Remove the draft line** under the article’s title.
6. **Pin the relative links.** Outside this repository the article’s links to
   `listing.rs`, `proof-report.json` and `reproduce.sh` need a permanent address.
   Use the last commit on `main` that changed this folder. The two revisions the
   article cites are older and don’t have these files.

   ```sh
   echo "https://github.com/bigthonk/exograph/blob/$(git log -1 --format=%H origin/main -- docs/launch/rattle-story)/docs/launch/rattle-story/"
   ```

Links into the code name a commit, so they survive the moves planned in
[#352](https://github.com/bigthonk/exograph/issues/352).

## Check the texts

From the repository root, with Python 3.9+, `rustc` 1.85+ and a full clone. It takes a
few seconds and uses no network. CI doesn’t run it.

```sh
python3 docs/launch/rattle-story/story_test.py
```

## Reproduce the proofs

You need x86-64 Linux with AVX2, 16 GiB of memory, Bazelisk as `bazel` and a
[bootstrapped compiler](../../../rattle/TOOLCHAIN.md) from Rattle
[`3237c1496`](https://github.com/anthropics/rattle/tree/3237c1496bb7566637d2bacf51c67d8c984d4e56).
`RATTLE_CHECKOUT` is the folder that holds both `antt/` and `rattle/`.

```sh
bash docs/launch/rattle-story/reproduce.sh "$RATTLE_CHECKOUT"
```

It builds in a temporary worktree with its own Bazel output and removes both. Set
`BAZEL_FLAGS` for options such as `--disk_cache=DIR`. On 25 December 2026 it printed

```text
earlier contract, original listing: accepted
earlier contract, always-empty: accepted
earlier contract, first-match-only: accepted
current contract, original listing: accepted
current contract, always-empty: rejected at loop-i-preserved
current contract, first-match-only: rejected at loop-i-preserved
```

A setup error or a failed download is not a rejection. The script counts a build as
rejected only when Bazel exits with 1 and names the goal `loop-i-preserved` of
`Gate::notes`.

## What was checked on 25 December 2026

| Check | Result |
| --- | --- |
| The listing at [`0daa01b4b`](https://github.com/bigthonk/exograph/tree/0daa01b4b08934e288796104a1d8dc4240648cc7) and [`c6a0cb7d1`](https://github.com/bigthonk/exograph/tree/c6a0cb7d1b5d4e003fa97a8317cde922213b3c93), as written and with each patch | As in the output above |
| Tests of the listing’s crate at `0daa01b4b` with `always-empty.patch` | 13 of 28 fail |
| Tests of the same crate at `c6a0cb7d1`, uncached | 32 of 32 pass |
| `bazel test //...` at `c6a0cb7d1`, both rewrites, recorded in [proof-report.json](proof-report.json) | Passed with exceptions: 74 test targets pass, and all 37 native crates build with proving on. The exceptions are test modules of four Rust-dialect crates, which are built unproved |

The tests are the Bazel target
`//rt/crates/exo_notes_gate:exo_notes_gate_rt_test`. To print the whole report, run

```sh
python3 rattle/toolchain/proof_report.py show docs/launch/rattle-story/proof-report.json
```

It exits with 4, which is how that tool says “passed with exceptions”.
