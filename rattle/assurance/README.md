# What has been proved about my memories?

| At Exograph `6f237a488` | What the native contract establishes | What remains open |
|---|---|---|
| Listing a vault | Every returned note belongs to that visible vault | Returning every eligible note (#429) |
| Paging a search | Every hit on a successful page satisfies the gate's visibility and content conditions | Ordered coverage and the meaning of `more` (#433) |
| Sealing a note index | Termination and row-count bounds | Preserving the supplied rows on success (#430), then the full index round trip |
| Saving a code graph | Decoding an encoded native graph gives the same graph | This theorem covers the codec only. It gives no guarantee about disk writes or the note index. |

**After this build**, [PR #524](https://github.com/bigthonk/exograph/pull/524)
closed #429. It proves that `Gate::notes` lists every matching row for a
single admitted vault in the sealed snapshot. Search completeness remains separate.

Generate the detailed table locally from the repository root with Python 3.9+
and Git. It includes the evidence links, commands, assumptions and a failed
mutation. No vault, credentials, Bazel installation or model calls are needed.

```sh
python3 rattle/assurance/report_test.py
mkdir -p target
python3 rattle/assurance/report.py > target/memory.md
```

## Which binary?

By default the script fingerprints the first `exograph` on PATH. For a server
or an MCP client, pass the executable from its launch command with
`--binary FILE`. A running
process might still be using an older file. The script reads the selected file
without executing it and omits local paths from the report.

- A byte match identifies one of the four original Rust
  [v0.1.0 distributions](https://github.com/bigthonk/exograph/releases/tag/v0.1.0)
  or one of the two recorded Bazel outputs below. **None of the native proofs
  apply to those releases or the Rust dialect binary.** Only the native
  target depends on the three native libraries through `exo_tools_rt`.
  A match does not establish how the program was installed, its configuration,
  or whole-program correctness.
- For other files the revision stays unknown. A match with an executable
  in the default Cargo output directories (`target/` for the original,
  `rattle/rust/target/` for the portable rewrite) is a hint. Shared target
  directories, different flags, signing or stripping can change the result.
  A file name or `--version` alone cannot distinguish the builds.

To reproduce the release fingerprints, check each archive against the
release's `SHA256SUMS`, then SHA-256 the **executable inside**. The Bazel
hashes were observed on one x86-64 Linux builder. Reproducibility elsewhere
is unknown. To compare, use Exograph `6f237a48849f7f5d64165c9940e45452145b93eb`,
Rattle `3237c1496bb7566637d2bacf51c67d8c984d4e56` and the
[toolchain](../TOOLCHAIN.md). Build `//...`
from `rattle/`, and SHA-256 `bazel-bin/rt/crates/exograph/exograph_rt` and
`bazel-bin/rust/crates/exograph/exograph`.

## Reading and refreshing the evidence

The report describes a particular build. It needs the recorded Exograph
commit in local Git history. In a shallow clone, fetch it first with
`git fetch origin 6f237a48849f7f5d64165c9940e45452145b93eb`. Each source
link resolves to a unique text fragment in that commit and in the checkout.
The script checks test names and adjacent single-line attributes, then uses
[the native checker](../rt/check.py) to validate the local proof settings
and target labels of the three table crates. A missing or ambiguous
reference exits nonzero before printing the table. Issue numbers are links
for follow-up and their live status is never queried.

These are reference checks. Only running the tests checks which cases the
build includes. The script cannot tell whether a changed contract
still implies a product claim. To refresh the table, read the contracts and
open goals again, run the proved builds, differential tests and Cargo tests,
and update the revision, observations and fingerprints together. Keep
failed or unrun checks explicit. Use the builder record tracked in
[#432](https://github.com/bigthonk/exograph/issues/432) for a new run.
The graph mutation tracked in [#431](https://github.com/bigthonk/exograph/issues/431)
is historical evidence from the crate notes.
