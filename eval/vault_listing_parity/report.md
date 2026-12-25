# Vault listing: proved, seen and not shown

Written by `run.py`. [README.md](README.md) says how to read it.

**No proof covers this binary, which Cargo built.** "Proved" is about the native `Gate::notes`. "Seen" is what this one binary answered on three synthetic roots.

## The binary

|  |  |
| --- | --- |
| Source revision | `59e9e925be6ace735f469d7c6d61818efba6ef92` |
| `rattle/rust` tree | `fe0ec062a838cdea034f5626d8d10cbff905e4ff` |
| Built with | `cargo build --locked --manifest-path rattle/rust/Cargo.toml -p exograph`, rustc 1.100.1 (20ddd0171 2026-11-25). Compiler and profile settings in the environment were left out; those of a Cargo config file outside the repository would not show here |
| Binary | SHA-256 `2708106c760205eb603d53045481e81b72a26037da9f08eb5dd37605a3d05d54`, `--version` says `exograph 0.1.0` |
| Ran on | Linux x86_64, Python 3.12.3 |
| Commands | `exograph sync --root ROOT --no-fetch`<br>`exograph serve --root ROOT --http 127.0.0.1:0 --ui`<br>`exograph credential issue --root ROOT --as IDENTITY [--for IDENTITY]`<br>`GET /api/graph`<br>`GET /api/graph?vault=V[&cursor=C]`<br>`POST /api/search {"query": "Synthetic line.", "mode": "literal", "scope": ["notes"], "limit": 200[, "cursor": C]}` |

## The proof

`bazel test` of `//rt/crates/exo_notes_gate:exo_notes_gate_rt` and `//rt/crates/exo_notes_gate:exo_notes_gate_rt_test` passed at Exograph `188423be6488a0b1f36d14a17a066e4c5f6a0908` with Rattle `3237c1496bb7566637d2bacf51c67d8c984d4e56`. This checkout has the same `rattle/rt/crates`. The run found every text that `clauses.py` quotes: the contract, the definitions it names and the names of its proofs. It read no proof body and ran no proof.

## Clause by clause

| Clause of `Gate::notes` | Proved (native) | Public operation | Seen (finite examples) | Gap |
| --- | --- | --- | --- | --- |
| unnamed: `HasAt … notes id r` | Every returned id is a row of the snapshot's note table | `GET /api/graph?vault=V`, every page; `search` with no vault named, every page | Held for 1546 notes in 25 listings; 1546 hits in 11 searches | The fixture's files stand for the rows. That the table holds what the files say is outside the proof |
| unnamed: `r.vault ≡ v` | That row belongs to the vault asked for | `GET /api/graph?vault=V`, every page; `search` with no vault named, every page | Held for 1546 notes in 25 listings; 1546 hits in 11 searches | `search` names no vault, so it shows only a row of a vault that is not the caller's, and not whether this clause or the next let it out |
| unnamed: `Visible g v` | If a row is returned, the read list admits the vault asked for. An empty result says nothing of the vault | `GET /api/graph?vault=V`, every page; `search` with no vault named, every page | Held for 1546 notes in 25 listings; 1546 hits in 11 searches | Only `search` can show it, and it adds matching and ranking of its own. `GET /api/graph` refuses the vault's name with `404` before it asks the gate. In `rattle/rust` the gate decides when it gives the handle, not again in `notes` |
| `complete`: which rows | For an admitted vault, the result is exactly the rows of that vault, each once | `GET /api/graph?vault=V`, every page; the counts of `GET /api/graph`; `search` with no vault named, every page | Held for 1546 notes in 25 listings, and 11 empty listings; 11 overviews; 1546 hits in 11 searches | The route splits, groups and pages the list. No clause covers that code |
| `complete`: their order | For an admitted vault, the rows are in table order | `GET /api/graph?vault=V`, every page; `search` with no vault named, every page | Held for 1546 notes in 25 listings; 1546 hits in 11 searches | The clause is about one vault. That table order is path order comes from sealing. `GET /api/graph` does not show the order between two folders of a page, or between a source and a derived note. `search` shows it on this fixture only: every hit has the same score, and such hits keep the order of the scan |
| `member` | Every row of an admitted vault is somewhere in the result | `GET /api/graph?vault=V`, every page; `search` with no vault named, every page | Held for 1546 notes in 25 listings; 1546 hits in 11 searches | Follows from `complete`; the same examples show both |
| ids | The clauses speak of row ids | none | nothing | **Not observable.** No answer carries a row id. A note is known by vault, path and title |
| a handle the gate does not admit | By the unnamed clause, the result is then empty | none | nothing | **Not observable.** No public operation passes a vault handle to a gate that did not make it |

What the proof takes as given:

| Assumption | What this run checks of it |
| --- | --- |
| The snapshot is the right one: a sealed index of the vault's files | Files to answer, on these roots only |
| The read list is the caller's reach. Credentials, identities and teams are outside | Readers written by hand from contract 7.3, for these callers only |
| The caller has a handle for the vault. That `Gate::vault` gives one for every admitted vault is not proved | Every readable vault was asked for by name, and `search` walks them all |
| Rattle, AnTT and the target model are right | Nothing |
| The code that runs is the native `Gate::notes`. **It is not, in a Cargo binary**: `rattle/rust` finds a vault's rows by offsets and has no proof | This run, and the native crate's differential tests |

## What was asked

| Root | Holds | Callers | Listings | of them empty | of several pages | Notes listed (expected) | Refusals | Search hits (expected) | Search pages | Problems |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| mixed | empty, shared and private vaults, seven callers, one path in five vaults | 7 | 25 | 6 | 0 | 98 (98) | 52 | 98 (98) | 7 | 0 |
| paged | listings of several pages, cut by count and by size, beside a private one | 2 | 6 | 0 | 5 | 1448 (1448) | 6 | 1448 (1448) | 9 | 0 |
| bare | a config and no vault on disk | 2 | 5 | 5 | 0 | 0 (0) | 5 | 0 (0) | 2 | 0 |

A clause is held up only when no answer of its operations has a problem of any kind. Otherwise the table says "Not shown" and names the kinds. It does not say that the clause is broken: the fault may lie in the route, the reach or the fixture's files.

| Kind of problem | Meaning |
| --- | --- |
| missing | an allowed note is not listed |
| hidden | a listed note is of a vault the caller may not read |
| elsewhere | a listed note is of another vault than the one asked for |
| unknown | a listed note is in no vault |
| layer | a source is listed as a derived note, or the other way round |
| repeated | a note is listed twice |
| order | notes are not in path order |
| served | a vault the caller may not read is answered or named |
| refused | a vault the caller may read is refused |
| wording | a refusal differs from that of a vault that never existed, or names another vault the caller may not read |
| count | a count in the answer differs from the notes it lists |
| shape | an answer is cut, over a page's limits, or not of the documented shape |

## Does the checker notice?

**Changed answers.** Each row changes what Alice was given in the `paged` root: her listing of `org`, the refusal of Bob's private vault, or her search. The counts in a listing agree with the change.

| Answer | Change | Must report | Reported |
| --- | --- | --- | --- |
| listing | nothing changed | nothing | nothing |
| listing | the first allowed note dropped | missing | missing |
| listing | the last allowed note dropped | missing | missing |
| listing | the last page dropped | missing | missing |
| listing | an allowed source dropped | missing | missing |
| listing | a private note added, under its own vault's name | elsewhere, hidden | elsewhere, hidden |
| listing | a private note added, under the listed vault's name | elsewhere, hidden | elsewhere, hidden |
| listing | a note swapped for the private one at the same path | elsewhere, hidden, missing | elsewhere, hidden, missing |
| listing | a note of another readable vault added | elsewhere | elsewhere |
| listing | a note that does not exist added | unknown | unknown |
| listing | a derived note listed as a source | layer | layer |
| listing | a note listed twice | repeated | repeated |
| listing | two notes of a page swapped | order | order |
| listing | two notes of different pages swapped | order | order |
| listing | a vault the caller may not read, answered with nothing in it | served | served |
| listing | a vault the caller may not read, listed | hidden, served | hidden, served |
| listing | a readable vault refused | missing, refused | missing, refused |
| search | nothing changed | nothing | nothing |
| search | an allowed hit dropped | missing | missing |
| search | the last page dropped | missing | missing |
| search | a hit in a private vault added | hidden | hidden |
| search | a hit that names no note added | unknown | unknown |
| search | a hit given twice | repeated | repeated |
| search | two hits of a vault swapped | order | order |
| search | a private vault named among those searched | served | served |

**Faulty builds.** Each row is one edit in a copy of `rattle/rust` (`FAULTS` in `run.py`), built and judged like the binary above.

| Edit | Must report | `/api/graph` | `search` |
| --- | --- | --- | --- |
| no change | nothing | nothing | nothing |
| a vault's first note is left out | missing | count, missing | missing |
| the next vault's first note is listed too | hidden | count, elsewhere, hidden, order | hidden, repeated |
| the gate admits every vault | hidden | nothing | hidden |
| the graph route takes any vault's name | served | served | nothing |

## Result

PASS on these examples. That is no proof about other vaults.
