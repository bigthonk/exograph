# Does the installed binary list a vault as the proof says?

Exograph has a proof about listing a vault, and it is about code that a Cargo binary does
not contain. This evaluation asks the Cargo binary the same questions from outside, on
three small roots, and says for each clause of the proved contract what was proved, what
was seen and what nobody can see. [report.md](report.md) is a recorded run.

| Word | What it means here |
|---|---|
| **proved** | AnTT checked it for every snapshot and every read list. It holds for the native `Gate::notes` in `rattle/rt`, which Cargo does not build |
| **seen** | One Cargo binary, built from `rattle/rust`, answered so on these roots. It says nothing about other vaults |
| **gap** | What the public operation adds, hides or cannot show |

## The proof

The [guarantee inventory](../../rattle/assurance/README.md) names it: since
[PR #524](https://github.com/bigthonk/exograph/pull/524), `Gate::notes` lists every
matching row of one admitted vault in the sealed snapshot, and no other row.

- Contract: [`Gate::notes`](../../rattle/rt/crates/exo_notes_gate/src/gate.rt), an unnamed
  clause, `complete` and `member`.
- Definitions: `all`, `NoteOf`, `Visible`, `admits`, `notes_from` and `In` in
  [specs/Lib.antt](../../rattle/rt/crates/exo_notes_gate/specs/Lib.antt).
- Proof: the invariant `gate-impl-Gate-notes`, the lemma `notes-member` and the answer
  `gate-impl-Gate-notes-returns-clause-member` in
  [proofs/](../../rattle/rt/crates/exo_notes_gate/proofs). The default tactic does the rest.

[clauses.py](clauses.py) quotes the contract, these definitions and the names of the proofs. A
run stops when one of the quoted texts has changed, so the map is not used for another
contract. No run here reads a proof body or proves anything. On 2026-12-25 the
[proof report](../../rattle/toolchain/REPORT.md) of `//rt/crates/exo_notes_gate/...` cited
`exo_notes_gate_rt` as "proved" and `exo_notes_gate_rt_test` as "tests passed", both from
Bazel's cache of the same inputs. The revisions are in the report here. The rest of the
module was not asked for.

## What the Cargo binary shows

- **`GET /api/graph?vault=V`** lists a vault: its sources, then its derived notes in pages.
  It is a route of the web UI's API, which `exograph ui` and `serve --http --ui` serve, also
  from a binary built without the UI's pages. None of the eight MCP tools lists a vault.
- **`search`** with no vault named walks every vault the gate shows. Every note of the
  fixture holds the same line once, so the hits are the notes.

The second is there because the first cannot show the clause on visibility. The route
refuses a vault's name before it asks the gate, so a binary whose gate admits every vault
answers all its listings correctly. The recorded faulty build shows just that, and `search`
finds it.

The order of a vault's notes takes both as well. The route groups a page by folder and sets
the sources apart, which hides the order between those. In `search` every hit of this fixture
has the same score, and such hits come in the order in which the vault's notes were listed.
That is evidence from this fixture, not a rule for other searches.

Row ids and a handle the gate did not give are not observable. The report marks them.

## Run it

From the repository root, with Python 3.9 or later, git and Cargo. No model, no key, and no
network but the loopback address once Cargo has its crates.

```sh
python3 eval/vault_listing_parity/parity_test.py          # check the evaluation without a binary
python3 eval/vault_listing_parity/run.py                  # build rattle/rust and judge it
python3 eval/vault_listing_parity/run.py --faults         # also build and judge four faulty copies
python3 eval/vault_listing_parity/run.py --binary FILE    # judge a file as it is
```

The report goes to standard output, `PASS` or `FAIL` to standard error. A failure exits 1,
and so does an error of the run itself, with Python's message in place of `FAIL`. With
`--binary` the report says that the source revision, and what built the file, are unknown:
`--version` does not tell them.
The build leaves out `RUSTC`, `RUSTFLAGS`, `CARGO_PROFILE_*` and their like, so that the
recorded command and compiler are the ones used.
To record a run, commit the sources first and save the output of `--faults` as `report.md`.

## How it is judged

- [fixtures.py](fixtures.py) is the oracle. It lists each vault's notes, and its readers by
  hand from [contract 7.3](../../docs/CONTRACT.md#7-version-2-scopes-identity-and-access).
  It never asks Exograph. The test compares the readers with
  [reach.py](../compare/reach.py), a second reading of the contract.
- [checker.py](checker.py) compares in both directions: every allowed note is there, once
  and in order, and nothing else is. Titles name their vault, so another vault's note at the
  same path does not pass. A page that is cut, a count that differs and a refusal that is
  worded unlike that of a vault that never existed are problems too.
- The checker is checked twice. It has to name the fault in real answers changed one way at
  a time, and in binaries built with one line of `rattle/rust` changed.

## Not covered

`folder` and `as_of` of the route, notes over 8 MiB, names that are not UTF-8, a vault that
changes between two pages, repositories, `exograph ui`, the MCP transports and the native
binary. CI does not run it.
