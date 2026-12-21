# exo_access (native): `exo_access_rt`

The pure half of `rattle/rust/crates/exo_access` written again in plain Rattle, with
contracts, AnTT specs and proofs (issue #10, phase 3). Bazel target and crate name
`exo_access_rt` (`//rt/crates/exo_access:exo_access_rt`), so that its tests can link the
Rust twin `//rust/crates/exo_access` beside it.

| Module | Holds | Contracts |
|---|---|---|
| `error.rt` | `Error` with the three variants this half returns, `code`, `message` (the reference's `Display`) | none |
| `identity.rt` | `is_name`, `IdentityKind`, `Identity`, `Chain`, `IdentityTrust`, `Caller` | accessors, `same_identity`, `copy`, `Chain::new`/`then` keep the identities; `Chain` carries the invariant `access.IsChain ids` (1 to 8 identities, no team first, agents after, none twice) |
| `vault_id.rt` | `VaultKind`, `VaultId`, `same_vault`, `vault_lt` | accessors (`name` is `None` only for `org`), `same_vault`, `org`, `unchecked`, `copy` |
| `org.rt` | `Ceiling`, `PersonEntry`, `AgentEntry`, `Org`, `OrgBuilder` with the reference's checks and messages | every lookup the decision uses: `has_person`, `has_agent`, `person`, `agent`, `teams_of`, `is_member`, `contains`; `ceiling_all`/`ceiling_none` |
| `reach.rt` | `Reach`, `owner_of`, `may_act_for`, `reach`, `may_read`, `may_write`, `default_write_vault`, `caller_from_flags`, `caller_from_agent_flag`, and the theorems `reach_never_grows`, `reach_after`, `write_within_read` | each tied to its twin in `specs/Access.antt` |
| `tests.rt` | the reference's access tests, and the differential tests (Rust dialect, `#![dialect(Rust)]`) | tests are proved safe, and run by `rattle_test` |

## What is proved

`bazel build //rt/crates/exo_access:exo_access_rt` proves every function: no undefined
behaviour anywhere, `#[total]` where marked, and these contracts. No `proved = False`, no
`unproved` module, no axiom.

1. **The decision is the reach** (`decide(reach, v)`). `reach(org, chain)` is `Ok r`
   exactly when `access.chain_ok org chain.ids` holds, and then for every vault `v`,
   `has r.read v ≡ access.reads org chain.ids v` and `has r.write v ≡ access.writes org
   chain.ids v` (`reach`'s clauses `ok`, `read`, `written`, `refused`).
   `Reach::can_read(v)` is `has self.read v`, and `may_read(org, chain, v)` is
   `access.may_read org chain.ids v`, that is `chain_ok ∧ reads`: a refused chain reads
   nothing. `may_write` likewise. Everything that leaves the crate and says "may see" is
   one of these, so it says exactly what the twin says. The twin
   (`specs/Access.antt`) is the table of contract 7.3, written as a membership test per
   vault: the org vault, `team/T` for each team of the first identity, the first
   identity's own vault, and for a person the vaults of the agents it or one of its
   teams owns (`owner_of`, with the left-owner rule of 7.1); then each later agent must
   be allowed to act for the first identity and keeps only its ceiling's kinds.
2. **Write within read.** `Reach` has the ghost field `within : Sub write read`. Every
   `Reach` that proved code makes keeps it, so it holds of every value of the type, not
   only of what `reach` returns. `can_write`'s clause `readable` and `may_write`'s clause
   `readable` (`may_write → may_read`) follow from it. Of the twins it is
   `write_within_read`'s contract, `writes → reads` (lemma `writes_reads`).
3. **Reach never grows along a delegation chain.** `reach_never_grows(org, chain)` is a
   function that does nothing when it runs; its contract is the theorem, checked by the
   build: for every list `more` of identities added after the chain, `chain_ok org (ids ++
   more) → chain_ok org ids` (a refused chain stays refused when it grows), and for every
   vault, `reads org (ids ++ more) v → reads org ids v`, and the same for `writes`. With
   the contract of `reach` (point 1) and that of `Chain::then` (`Ok c → c.ids ≡ ids ++ [
   agent ]`), it is a statement about the code: what `chain.then(a)` reaches, `chain`
   reaches. Two more clauses say it of the decision functions themselves
   (`decide_read`, `decide_write`: `may_read`/`may_write` of the longer chain imply them
   of the shorter). `reach_after(org, chain, agent)` composes it in code: it calls
   `chain.then(agent)`, `reach` on both chains, and its contract says that the two lists
   it returns are the reaches of `chain` and of `chain ++ [agent]` (per vault, `has ≡
   reads`/`writes` of the twin) and that the longer chain's read and write lists are
   within the shorter's (`vaults.Sub`). The proof is lemmas by
   induction in `proofs/Facts.antt` (`ok_prefix`, `reads_prefix`, `writes_prefix`,
   `may_read_prefix`, `may_write_prefix`), which use the chain's invariant: a chain is
   never empty.
4. **A chain is well formed.** `Chain` has the ghost field `shape : access.IsChain ids`:
   one to eight identities, the first not a team, every later one an agent, no two the
   same (`same_id`). `Chain::new` proves it from its checks, with loop invariants for
   both of its loops; every other constructor goes through `new`.
5. **The rest of the decision's surface.** `default_write_vault` returns exactly the
   chain's private vault (`access.own_vault first`: `agent/A` for an agent, `person/P`
   for a person), which the first identity alone writes (`base_write`, for every org).
   `caller_from_flags` and `caller_from_agent_flag` return only chains the organisation
   allows (`chain_ok`).

Planted bugs were refused, so these contracts are not vacuous: adding the teams' vaults
read-only in `base`, keeping every kind in `keep`, skipping an agent's ceiling in
`narrow`, letting `may_read` answer `true` for a refused chain, and not comparing the
first identity with the others in `Chain::new`, and `default_write_vault` returning the
org vault each left goals.

## How the proof is built

- Each lookup is a `for` loop over a slice with the invariant "the twin of the whole
  list equals the twin of what is left" (`proofs/Invariants.antt`), the pattern of
  Rattle's `REFERENCE.md`. The accumulating loops (`keep`, `base`, `narrow`,
  `add_owned_agents`) say the same per vault, with the part already done.
- Strings are compared with `==` on `&str` and `String`, whose contract is
  `cmp.text_eq`; `text_eq-eq` turns it into equality where a proof needs it.
- `reach` is split into `check_all`, `base`, `add_owned_agents` and `narrow`, each with
  its own contract, so each goal is small. The error messages are built only on the
  refusing paths and carry no contract.
- `insert_sorted` asks `holds` first and returns early when the vault is there; the
  reference finds the place first and then compares. The list is the same either way
  (sorted, no repeats), and the early return needs one fact instead of two.
- The default tactic is `with_lists` with `has-append`, `has_inserted`, `append-nil` and
  `append_assoc`. Nine goals are answered by hand in `proofs/Lib.antt`: the five
  clauses of `reach_never_grows`, the two of `reach_after`, `Chain::new`'s invariant at
  its end, and `insert_sorted`'s early return.
- Runs: about a dozen `.dev` checks from the first compile to "passes its trial".

## Open goals and what is not claimed

No goal is open. What the contracts leave unsaid:

- **Order and uniqueness of `Reach`'s lists.** They are sorted by (kind, name) with no
  repeats, as the reference's sets iterate, but no contract says so. `vault_lt` has no
  contract, and the twin is a membership test, so the lists could be in any order and
  still prove. The differential test compares them in order with the Rust twin.
- **The confidentiality corollaries of 7.1 and 7.3** (NOTES of the Rust crate, property
  4: `person/P` is read only by chains that start with `person:P`, an agent's vault is
  written only by chains that start with it, a suspended agent's vault is in no reach).
  They follow from the twin by unfolding, but are not stated as contracts here. The
  reference's `what_a_chain_reaches` and `a_chain_that_is_refused_stays_refused_when_it_grows`
  are ported as tests over this crate's own chains (the latter up to length 4).
- **Parsing.** `is_name`, `Identity::parse`, `VaultId::parse`, `Chain::parse` and
  `OrgBuilder` are proved free of undefined behaviour, with no functional contract. They
  are differential-tested.
- **Error messages** carry no contract; they are compared with the Rust twin's.

## What is not ported, and why

The credential half of the Rust crate (`token`, `stored`, `time`, `store`,
`credential`: tokens, the credential file's JSON, RFC 3339 times, `DirStore` and
`MemStore`, about 1,450 lines) stays in `//rust/crates/exo_access`. It is the IO shell
(files with modes, renames, `/dev/urandom`), which issue #10 leaves in the dialect
crates, and its NOTES already plan it as a crate of its own (`exo_credential`). The pure
parts of it (`time.rs`, the JSON of `stored.rs`) are candidates for a later native crate.
`Error` therefore has only `InvalidArgument`, `Refused` and `Config`.

## Differences from the Rust twin

Behaviour is the Rust twin's unless listed here; the differential tests check it.

- `Display` and `FromStr` are not implemented: `Identity::text`, `Chain::text`,
  `VaultId::text` and `Error::message` give the same text as the Rust `to_string()`.
- No derived `PartialEq`/`Ord`/`Clone`/`Hash` on the data types: `same_identity`,
  `same_vault`, `vault_lt` and `copy` are written out, so their contracts are plain.
- `Ceiling::ALL`/`NONE` are the functions `ceiling_all()`/`ceiling_none()`;
  `Chain::MAX_LEN` is the constant `MAX_LEN`; `VaultKind::parse` is `parse_kind`.
- `Org::agent` and `has_agent` take the first agent of a name; the builder keeps names
  unique, so this is the reference's lookup.

## Differential tests

`src/tests.rt`, in the Rust dialect, with `test_deps = ["//rust/crates/exo_access"]`.
Each builds the same input in both crates and compares the answers as text:

- every chain of one to three identities over the test organisation's names (12
  identities, 1,884 chain texts), in two organisations (the reference's `org()` and
  `org_with(["platform", "ops"])`, where juno may call ops-bot): `Chain::parse`, `reach` (both lists in order, or the
  error's code and message), `may_read` and `may_write` for 26 vaults, `may_act_for`
  for 8 agents, `default_write_vault`;
- chains of four to nine identities (a fixed pseudo-random sequence and the
  longest distinct ones from each start): `Chain::parse`, `reach`, `prefix` for every
  length and `usize::MAX`, and `then` with each of 12 identities;
- `owner_of` for every name in both organisations; `caller_from_agent_flag` for 19
  names, bad ones included (callers compared by chain, trust and credential);
- 39 texts, hostile ones included, through `is_name`, `Identity::parse`,
  `VaultId::parse`, `Chain::parse` and `caller_from_flags` (with four `--for` values);
- 21 organisations, most of them refused, through `OrgBuilder` (the message of each
  refusal), and for the accepted ones and both test organisations every entry field by
  field (names, teams, owners, the ceiling for each kind) and the lookups `has_person`,
  `person`, `agent`, `teams_of` and `is_member`.

There are 27 tests: 18 for the reference's 19 access tests (some merged or condensed;
what a condensed test drops is covered by the differential and property tests), the 2
of its
`properties.rs`, and 7 differential ones.

The tests that call the Rust twin are `#[unconfined]`: a Rust-dialect crate may do any
IO, so its callers must be allowed to.

## Library gaps met

None blocked the port. Worth knowing:

- `Ok ()` cannot be written in a clause; write `Ok tt`.
- `as` is a reserved word in AnTT, so a pattern variable cannot be named `as`.
- A contract cannot see a derived `PartialEq` in a usable form without the derive
  shapes; writing the comparison out was simpler.
- Calling a Rust-dialect crate from a test needs `#[unconfined]` on the test and on every
  helper on the way.

## Size and build

| | Lines |
|---|---|
| Code (`src/*.rt` without tests) | 1,717 |
| Tests (`src/tests.rt`) | 975 |
| Specs (`specs/*.antt`) | 267 |
| Proofs (`proofs/*.antt`) | 357 |

`bazel build //rt/crates/exo_access:exo_access_rt` took 86 s from scratch with the
Rattle library already proved (from the disk cache), 16 to 24 s after later edits, and
`bazel test //rt/crates/exo_access:exo_access_rt_test` 19 to 35 s; `.dev` checks take about
20 s. The
crate is over the conventions' thousand lines; the clean split is `org` + `identity` +
`vault_id` (the data) and `reach` (the decision), if proofs grow slow.
