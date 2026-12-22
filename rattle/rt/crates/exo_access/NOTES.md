# exo_access (native): `exo_access_rt`

`rattle/rust/crates/exo_access` written again in plain Rattle, module for module, with
contracts, AnTT specs and proofs (issue #10, phase 3): the access decision (PR #28) and
the credential half (tokens, credential files, RFC 3339 times, the stores and the rules
of contract 7.4). Bazel target and crate name
`exo_access_rt` (`//rt/crates/exo_access:exo_access_rt`), so that its tests can link the
Rust twin `//rust/crates/exo_access` beside it.

| Module | Holds | Contracts |
|---|---|---|
| `error.rt` | `Error` with the twin's six variants, `code`, `message` (the reference's `Display`) | none |
| `identity.rt` | `is_name`, `IdentityKind`, `Identity`, `Chain`, `IdentityTrust`, `Caller`; `split_at_byte`, `pieces`, `read_part` (the parsers' byte-level steps) | accessors, `same_identity`, `copy`, `Chain::new`/`then` keep the identities; `Chain` carries the invariant `access.IsChain ids` (1 to 8 identities, no team first, agents after, none twice, names that keep the rule), and `Identity` the invariant `name_ok name`, both also stated as clauses of `Chain::identities`/`text` and `Identity::name` for other crates; `is_name`, `as_str`, the kind and trust parsers, `text` and `to_strings` are their twins in `specs/Texts.antt`; `Identity::parse`, `Chain::parse` and `IdentityTrust::parse` read back what `text`/`as_str` write (point 10) |
| `vault_id.rt` | `VaultKind`, `VaultId`, `same_vault`, `vault_lt` | accessors, `same_vault`, `vault_lt` (`vaults.lt`), `org`, `unchecked`, `copy`; `as_str`, `parse_kind`, `text` are their twins, and `VaultId::parse` reads back what `text` writes (point 10) |
| `org.rt` | `Ceiling`, `PersonEntry`, `AgentEntry`, `Org`, `OrgBuilder` with the reference's checks and messages | every lookup the decision uses: `has_person`, `has_agent`, `person`, `agent`, `teams_of`, `is_member`, `contains`; `ceiling_all`/`ceiling_none` |
| `reach.rt` | `Reach`, `owner_of`, `may_act_for`, `reach`, `may_read`, `may_write`, `default_write_vault`, `caller_from_flags`, `caller_from_agent_flag`, and the theorems `reach_never_grows`, `reach_after`, `write_within_read`, `first_bounds` | each tied to its twin in `specs/Access.antt`; a `Reach`'s lists are sorted with no repeats (point 11) |
| `token.rt` | the token format, `is_id`, `token_id`, `token_hash`, `same_hash`, `format_token`, `RandomSource`, `OsRandom`, `new_token` | `is_id` is its twin; `token_id` returns only an id that `is_id` accepts, cut from a text of the token's shape; `token_hash` is SHA-256; `same_hash` is true exactly when the hashes are equal; `format_token` gives `exg_` ++ `hex id` ++ `_` ++ `hex secret`, and its id is an `is_id` |
| `time.rt` | `format_rfc3339`, `parse_rfc3339`, `rfc3339_round_trip`; the calendar arithmetic and digit readers copied from `exo_vault_rt` | total; a parsed time is within 2^46 s of 1970; `parse_rfc3339(format_rfc3339(t)) ≡ Some t` for the years 0 to 9999 (point 13) |
| `stored.rt` | the credential file's JSON: `to_json` (an `exo_json_rt` object, printed by its `to_string`), `file_text` (it and a line feed, what the store holds), `from_json` (`read_written` by `exo_json_rt::parse` on the text without its final line feed, then `read_any`, a reader for exactly that shape), `json_round_trip`, `writable` | `from_json` is total for every text; what it reads has an `is_id` id, and an `is_id` parent if any; `from_json(file_text(c)) ≡ Ok c` for every `js.Writable c` (point 14) |
| `store.rt` | `CredentialStore`, `DirStore` (`#[unconfined]` methods), `MemStore` | `MemStore::find` stays in bounds |
| `credential.rt` | `Credential`, `Issued`, `Listing`, `load`, `list_all`, `list`, `check_expiry`, `issue`, `revoke`, `authenticate`, `authenticate_line`, `line_top`, `state`, `exchange_expiry`, `exchange`, `is_prunable`, `prune`, `parse_duration` | see "What is proved", points 6 to 9 |
| `tests.rt`, `credential_tests.rt` | the twin's tests, and the differential tests (Rust dialect, `#![dialect(Rust)]`) | tests are proved safe, and run by `rattle_test` |

## What is proved

`bazel build //rt/crates/exo_access:exo_access_rt` proves every function: no undefined
behaviour anywhere, every function total (see "Totality" below), and these contracts.
No `proved = False`, no `unproved` module, no axiom.

**Totality.** The crate is `#![total]`: every function ends and does not panic, in both
halves, the parsers (`is_name`, `Identity::parse`, `Chain::parse`, `VaultId::parse`,
`OrgBuilder`) and `from_json` included. A function generic over `CredentialStore` or
`RandomSource` is total when its store's and source's methods are (Rattle's rule for
generic functions): with `MemStore` and a source whose `fill` is total, `issue`,
`exchange`, `prune` and the rest are total. Out of scope by design, and `#[partial]`:
`DirStore`'s methods (`ensure_dir`, `read`, `write`, `names` and `remove` do IO whose
ending depends on the file system; `describe` formats a `Path`, whose `Display` has no
contract in `std`), `OsRandom::fill` (the system's random source), and the test
functions in `tests.rt` and `credential_tests.rt` (they may panic, through `assert!`
and `unwrap`, and many call the Rust twin). A planted loop that does not shrink in
`insert_text`, which has no mark of its own, was refused, so the crate default reaches
it.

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
   same (`same_id`), and every name keeping the name rule (`texts.names_ok`).
   `Chain::new` proves it from its checks, with loop invariants for both of its loops;
   every other constructor goes through `new` or copies a `Chain`. The names come from
   the identities themselves: `Identity` has the ghost field `named : texts.name_ok name
   ≡ true` (`name_ok` is the twin of `is_name`), which `Identity::new` and `parse` get
   from their check, `copy` keeps from `self`, and `Identity::unchecked` asks of its
   caller (`requires`). Its one caller, `owner_of` in `reach.rt` (a suspended agent's
   first team), gets it from `AgentEntry`'s ghost field `named : texts.all_names teams ≡
   true`, which `OrgBuilder::agent` gets from `team_list` (clause `named`: every team
   name it returns was checked). The elements of a `Vec` do not bring their invariants
   into a goal, but the element of a `for` loop does, so `Chain::new` collects them with
   `all_named`, a loop with an empty body whose invariant is `names_ok` of what is left.
5. **The rest of the decision's surface.** `default_write_vault` returns exactly the
   chain's private vault (`access.own_vault first`: `agent/A` for an agent, `person/P`
   for a person), which the first identity alone writes (`base_write`, for every org).
   `caller_from_flags` and `caller_from_agent_flag` return only chains the organisation
   allows (`chain_ok`).

6. **Tokens and ids** (`token.rt`). `is_id(s) ≡ tk.is_id s` (twelve lowercase hex
   digits, so a safe file name). `token_id(t)` returns `Some(id)` only when `t` has the
   token's shape (`tk.is_token`: 81 bytes, `exg_`, twelve lowercase hex digits, `_`,
   64 lowercase hex digits) and `id` is bytes 4 to 16 of it; so every id that reaches a
   store came out of `is_id`. `token_hash(t)` is `sha256 t` (`exo_hash_rt`'s spec, and
   its FIPS 180-4 form, clause `fips`). `same_hash(a, b)` is true exactly when `a ≡ b`
   (`exo_hash_rt`'s constant-time `ct_eq`). `format_token` returns `hex id` and `exg_ ++
   hex id ++ _ ++ hex secret`, and its id is an `is_id` (clause `is_id`: `hex_encode`'s
   text decodes to the six bytes, and decoding takes only lowercase digits, two a byte:
   `proofs/Token.antt`); so is the id `new_token` returns.
7. **Credential files** (`stored.rt`). `from_json` is total: every reader function
   returns where it stopped, and its contract says the position moves forward and
   stays in the text, which gives each loop its measure. A credential it reads has an id that `is_id`
   accepts, and so has its parent, if it names one; its chain is a `Chain`, so it
   keeps `IsChain`. Besides `read_any`, `from_json` calls exo_json_rt's `parse`, `Map`
   and `to_string` (point 14), which are total too. `load(store, id)` returns only the credential named `id`, and
   only for an `id` that `is_id` accepts (`c.id ≡ id`).
8. **The rules of contract 7.4** (`credential.rt`), each over any store and any random
   source:
   - `is_live(now)` is true exactly when the credential is not revoked and not expired
     (`cred.Live`).
   - `check_expiry` is `Ok` exactly when the expiry is after `now`, at most ten years
     after it, and `now` plus ten years fits an `i64` (`cred.ExpiryOk`).
   - `issue` returns a credential only for a chain the organisation allows
     (`access.chain_ok`, from `reach`'s contract), with the expiry it was given, which
     meets `ExpiryOk`, created `now`, not revoked, and with no parent.
   - `issue` and `exchange` (clauses `id` and `token`): the new credential's id is an
     `is_id`, and the hash it keeps is the SHA-256 of the token they return.
   - `exchange` returns a credential whose chain is the parent's with `agent:<agent>`
     added, which the organisation allows; whose parent is the one exchanged, created
     `now` and not revoked; and whose expiry `e` is after `now`, at most an hour after
     it, and **never after the parent's expiry** (`cred.ExchangeExpiry`).
     `exchange_expiry` says the same.
   - `revoke` returns the credential named `id`, revoked.
   - `authenticate` and `authenticate_line` return only a live credential, the one the
     token names (`c.id` is bytes 4 to 16 of a text of the token's shape).
   - `state` says `live` only when the credential and every credential up its line of
     parents are live and present in `all`, with at most eight credentials in the line
     (`cred.LineLive all c now 7`); `line_top` returns a top only under the same rule,
     with one more link, as the reference walks one step further (`LineLive … 8`).
     `proofs/Lines.antt` has the step lemma both loop invariants use.
   - `is_prunable` is true only for an exchanged credential (it has a parent) that has
     expired at `now`: an issued credential, or a live one, is never pruned.
   - `parse_duration` returns only a number of seconds above 0 and at most ten years.
9. **Confinement.** The rules are generic over `CredentialStore` and `RandomSource`
   and carry no IO permission. The only `#[unconfined]` functions outside the tests are
   `DirStore`'s methods and `OsRandom::fill`, so a caller that uses `MemStore` and a
   seeded source is proved to do no IO, and only a caller that names `DirStore` or
   `OsRandom` may.

10. **Texts read back** (`identity.rt`, `vault_id.rt`, `specs/Texts.antt`,
   `proofs/Texts.antt`). What the crate writes, it reads back:
   - `Identity::text` is `texts.id_text i` (`<kind>:<name>`), `Chain::to_strings` is
     `map id_text ids`, and `Chain::text` is `texts.chain_text ids`, the `" > "` join
     of `to_strings` (`joined arrow`). `Chain::actor` is the last identity
     (`last`: `get_elem? ids (length ids - 1) ≡ Some result`).
   - `Identity::parse`, clause `round_trip`: for every identity `i` whose name keeps the
     name rule (`texts.name_ok`, the twin of `is_name`; every `Identity` keeps it, point
     4), a text equal to `id_text i` gives `Ok i`.
   - `Chain::parse`, clause `round_trip`: for every list `ids` with `access.IsChain ids`
     (what every `Chain` keeps, names included), a text equal to `chain_text ids` gives
     a chain of exactly `ids` (`texts.ok_ids result ≡ Some ids`). So `to_strings` of
     what it gives is `map id_text ids` and its `actor` is the last of `ids`.
     `Chain::new`'s clause `accepts` (a list with `IsChain` is accepted) is the last
     step.
   - `IdentityTrust::parse` is `texts.trust_of` and, clause `round_trip`,
     `parse(as_str t) ≡ Some t` for both trusts. `IdentityKind::parse` and `parse_kind`
     are `texts.kind_of` and `texts.vault_kind_of`.
   - `VaultId::parse`, clause `round_trip`: for every well-formed vault id `v` (the org
     vault with no name, any other with a name that keeps the rule: `texts.vault_ok`), a
     text equal to `texts.vault_text v` (`org` or `<kind>/<name>`) gives `Ok v`.
   The main lemma is `pieces_chain` (`proofs/Texts.antt`): cutting `chain_text ids` at
   its `>`s and trimming each part gives `map id_text ids`, as the text of an identity
   is not empty and has no whitespace and no `>` (`Words`, `solid`).

11. **A reach is in order, with no vault twice** (`reach.rt`, `specs/Vaults.antt`,
   `proofs/Order.antt`). `vault_lt` is `vaults.lt` (by kind rank, then `text_cmp` of the
   names). `Reach` has the ghost field `ordered`: both lists are `vaults.sorted`, each
   vault before every later one, which `Reach::read` and `Reach::write` also state
   (clause `ordered`). `insert_sorted` keeps a list sorted (its loop passes only vaults
   before the new one, `all_before`, and stops at the end or at one that is not:
   `stops_at`), and so does `keep` (`sorted_skip`). `lt` is a strict total order up to
   `same` (`lt_total`, `lt_trans`, from `text_total` of Rattle's library), so a sorted
   list holds no vault twice: `all_after x xs → has xs x ≡ false` (`after_not_has`),
   hence `sorted_no_twice` (`vaults.no_twice`, by `same`), which `Reach::read` and
   `Reach::write` state too, for other crates, which see neither the ghost field nor
   this crate's lemmas.

12. **What the first identity bounds** (`first_bounds`, `specs/Access.antt`,
   `proofs/Bounds.antt`), the confidentiality statements of 7.1 and 7.3 (property 4 of
   the Rust crate's NOTES). `first_bounds(org, chain)` does nothing when it runs; its
   contract, about the twins: `person/P` is read only by a chain that starts with
   `person:P` (`person_read`: `reads … (person/P) → starts_with ids Person P`), `agent/A`
   is written only by a chain that starts with `agent:A` (`agent_write`), and the vault
   of a suspended agent (`owner_of` gives `None`) is read by no chain (`suspended`:
   `may_read … (agent/A) ≡ false`). With `reach`'s and `may_read`'s contracts they hold
   of the code; `the_first_identity_bounds_the_reach` runs them on every chain of up to
   three of the test organisation's identities.
13. **Times read back** (`time.rt`, `specs/Time.antt`, `proofs/Time.antt`,
   `proofs/Calendar.antt`). For every time `t` of the years 0 to 9999
   (`time.in_years t`: from `0000-01-01T00:00:00Z`, -62,167,219,200, to
   `9999-12-31T23:59:59Z`, 253,402,300,799), `format_rfc3339(t)` is the stamp of `t`
   (clause `text`: `time.Stamp t result`, the bytes `YYYY-MM-DDThh:mm:ssZ` of a real
   date and the second of its day, with `t ≡ days_from_civil y m d · 86400 + s`), and
   `parse_rfc3339` of the stamp of `t` is `Some t` (clause `round_trip`). The function
   `rfc3339_round_trip(t)`, which returns `parse_rfc3339(&format_rfc3339(t))`, has the
   contract `in_years t → result ≡ Some t`. Outside those years the text has a sign or
   five digits and does not read back (tested on both edges). The calendar is
   `exo_vault_rt`'s `date.rt`, copied with its contracts: `days_from_civil` is its spec
   (`calendar`), and `civil_from_days` and it are inverse both ways (`round_trip`,
   `inverse`). What this crate adds: the date that `civil_from_days` returns is real
   (`civil-real`: were its day past the end of its month, the same day count would be
   that of a real date in the next month, and `inverse` would have returned that one);
   the days of a date a month on (`next-month`, with `before-step`, the length of a March
   year); and the digits of the stamp (`stamp-reads`). In-range years are written digit
   by digit (`stamp`, `push_two`), which gives `format!`'s text for them; other years
   still go through `format!`. The zone that ends a time is read by `zone_offset`, whose
   clause `utc` says that a `Z` right after the seconds is 0.
14. **Credential files read back** (`stored.rt`, `specs/Json.antt`, `proofs/Json.antt`).
   Built on `exo_json_rt`'s contracts (#233, #260), not on a second proof of a JSON
   parser. For every credential `c` that is `js.Writable` (its id, and its parent if
   any, are `is_id`; its times are of the years 0 to 9999), `to_json(c)` is the text of
   the JSON value `js.json_value c`, an object of the keys `v`, `id`, `chain`,
   `created`, then `expires`, `parent` and `revoked` when set, then `token_sha256`,
   with the values the twin writes (`1`, the id, `chain_text`, `time.rfc_text` of each
   time, `hex` of the hash). Clause `json` of `to_json` says `js.JsonOf c result`: the
   text `Shows` that value, `Fits` the parser's depth 127, and parses to no other
   value; and the fields read back (`IsChain` of the chain, `Stamp t (rfc_text t)` for
   each time, `unhex_exact 32 (hex h) ≡ Some h`). A file holds that text and a line
   feed: `file_text(c)`, what `issue`, `exchange` (`new_credential`) and `revoke`
   write, has the clause `json`
   (`Writable c → (t) × JsonOf c t × (result ≡ t ++ [10])`). `from_json`'s clause
   `round_trip` says `Writable c → JsonOf c t → text ≡ t ++ [10] → result ≡ Ok c`, and
   `json_round_trip(c)`, which returns `from_json(&file_text(c))`, has the contract
   `Writable c → result ≡ Ok c`: the file the crate writes for `c` reads back as `c`.
   `writable(c)` checks `Writable` (its `true` implies it), and the tests call
   `json_round_trip` on the credentials it accepts.
   `to_json` builds an `exo_json_rt` `Map` (`put_text`, `put_time`, `put_parent`, each
   with the clause that the map is the old one with the key inserted, and that key and
   text are UTF-8) and prints it with `to_string`, whose clauses give `Shows`, `Fits`
   for a `Plain` value of UTF-8 texts no deeper than 127, and `reparses` (a text that
   `Shows` a plain value parses only to it). `from_json` first takes off a final line
   feed (`without_line_feed`, a cut at an ASCII byte) and tries `read_written` on the
   rest: `exo_json_rt::parse`, then each field from the object by its key (`text_at`,
   `time_at`, `parent_at`), `Chain::parse`, `parse_rfc3339` and `hex_decode_array`,
   and it returns the credential only if `to_json` of it is the text byte for byte.
   Otherwise `read_any`, the twin's reader, gives the answer and its error messages,
   on the whole text.
   On a written text, `parse`'s clause `complete` (from `Fits`) gives a value, and
   `grammar` with `reparses` makes it `json_value c`; the lookups (`lookup-id` …
   `lookup-rest`) give each field; the round trips of `Chain::parse` (point 10),
   `parse_rfc3339` (point 13) and hex (`Hashed`) give each field's value; so the
   credential read is `c` (`fields-same`), and the text written again is the text,
   since a value is shown by one text only (`shows-unique`, by mutual induction on
   values, items and fields). For `JsonOf` to name the times, `format_rfc3339` has the
   new clause `exact` (`time.in_years t → result ≡ time.rfc_text t`), from the clauses
   `formula` of `civil_from_days` and its three steps (`specs/Time.antt`).

Planted bugs were refused, so these contracts are not vacuous: adding the teams' vaults
read-only in `base`, keeping every kind in `keep`, skipping an agent's ceiling in
`narrow`, letting `may_read` answer `true` for a refused chain, and not comparing the
first identity with the others in `Chain::new`, and `default_write_vault` returning the
org vault each left goals. In the credential half, each of these left goals too:
`exchange_expiry` ignoring the parent's expiry, `is_live` taking `now <= at`,
`check_expiry` allowing one second more, `load` not comparing the id, `state` calling a
credential with a missing parent `live`, `state` allowing a line of nine, `line_top`
returning a top when a parent is missing, `exchange` building the chain from a prefix,
`revoke` not setting the time, `is_prunable` not asking for a parent,
`duration_seconds` allowing 0, `from_json` not checking the parent's id, and
`token_id` not checking the `_` after the id. For the texts (point 10): `Chain::text`
joining with `" >"`, and `pieces` keeping the whitespace before a `>`, each left
goals; false clauses (`split_at_byte` giving the name as the kind, `Identity::parse`
giving a team, `VaultId::parse` giving the org vault) were refused. For the names, the
order and the bounds: `Identity::new` or `team_list` checking only that a name is not
empty, `owner_of` making the team identity from the agent's name, `Identity` without
its field `named`, `insert_sorted` inserting at the front, `keep` putting each vault
first, `vault_lt` reversing the kinds, `token_hash` skipping the first byte,
`format_token` returning the secret's hex as the id, `new_credential` hashing the id,
and `person_read` claiming a chain that starts with an agent each left goals. For the
times (point 13): `stamp` writing the day before the month, `parse_rfc3339` adding 1 to
the year, `format_rfc3339` writing the year 10000 as a stamp, `zone_offset` reading `Z`
as 1 s, `in_years` one second longer, and `is_leap` taking every 200th year each left
goals. For the credential file (point 14): `to_json` writing `parent` before `expires`
or `v` as 2, `read_written` swapping `expires` and `revoked` or looking up the hash
under another key, `writable`'s year check one second longer or taking any parent,
`from_json` always calling `read_any` or giving `read_written` the whole text,
`without_line_feed` keeping the line feed, and `file_text` ending with a space each
left goals.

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
- The default tactic is `with_lists` with `has-append`, `has_inserted`, `append-nil`,
  `append_assoc`, `all_names_snoc` (`proofs/Texts.antt`, by induction: a list of names
  that keep the rule, with one more, for `team_list`'s loop), and `sorted_skip` and
  `all_before_snoc` (`proofs/Order.antt`, for `keep`'s and `insert_sorted`'s loops).
  Twelve goals are answered by hand in `proofs/Lib.antt`: the five clauses of
  `reach_never_grows`, the two of `reach_after`, the three of `first_bounds` (the
  lemmas of `proofs/Bounds.antt`), `Chain::new`'s invariant at its end (whose last part,
  the names, is `all_named`'s contract), and `insert_sorted`'s early return. Five more
  are in `proofs/Order.antt` (`insert_sorted`'s loop and its clause `ordered`, and the
  clauses `ordered` of `Reach::read` and `Reach::write`) and `proofs/Token.antt`
  (`format_token`'s `is_id`).
- The parsers of point 10 are written so that the default tactic proves most of them:
  each byte-level step is a loop whose state is the arguments of a recursive twin
  (`pieces_go`, `find_from`, `all_ascii`, `all_rest`), with the invariant "the twin of
  the whole is the twin of the state and what is left". The loops of `text`,
  `to_strings`, `is_name`, `byte_at`, `pieces` and `all_ascii`, and the round trips of
  `split_at_byte`, `Identity::parse`, `IdentityTrust::parse`, `Chain::new`'s
  `accepts` and the texts themselves took no hand answer. Eight goals are answered by
  hand: `read_part`'s two (an identity's text is ASCII, so UTF-8), `Chain::parse`'s
  four (the loop over the parts, with the invariant "if the parts are the texts of
  `ids`, the identities read so far are the first `i` of `ids`"), and
  `VaultId::parse`'s two (a case split on the kind, `vault_cases`).
- The times (point 13): the default tactic is now led by `auto`. `exo_vault_rt`'s
  calendar proof is copied (`proofs/Calendar.antt` and `civil_from_days`'s `inverse` in
  `proofs/Lib.antt`), since another crate's proofs cannot be imported. `proofs/Time.antt`
  answers five goals: `format_rfc3339`'s `text` on the stamp path, `parse_rfc3339`'s
  `round_trip`, `rfc3339_round_trip`, and the two digit readers' (`digit_at`'s `digit`
  and the overflow branch of `two_digits`). The calendar lemmas (`before-step`,
  `next-month`, `civil-real`) fell to `grind`, as did `format_rfc3339`'s `text` for the
  years outside 0 to 9999 (they are outside `in_years`) and every path of
  `parse_rfc3339` that returns `None`. Moving the fraction and zone into `zone_offset`
  kept the one remaining goal of `parse_rfc3339` small. Five `.dev` runs from the first
  compile to "passes its trial".
- The credential file (point 14): `proofs/Json.antt` answers `to_json`'s `json` (the
  chain of `Map::insert`s is `json_map c`, `built`; the value is `Plain`, no deeper
  than 1 and of UTF-8 texts, `plain-json`, `utf8-json`) and the 13 goals of
  `read_written`'s `round_trip`, one for each way it returns: each `None` contradicts
  a lookup or a field's round trip, and the last, `Some`, uses `fields-same`,
  `shows-unique` and `text_eq-eq`; and `without_line_feed`'s clause (the cut is a
  boundary, `before_ascii`, and keeps `t`, `lf-take`). `put_text`, `put_time`,
  `put_parent`, the readers `text_at`, `time_at`, `parent_at`, `writable`, `file_text`,
  `from_json`'s `round_trip` and `json_round_trip` fell to the default tactic, as did the formulas of
  `civil_from_days` and `format_rfc3339`'s `exact`.
- Runs: about a dozen `.dev` checks from the first compile to "passes its trial" for
  the access half, and about fifteen for the credential half. Most of its goals fell to
  the default tactic once the loops had invariants (`proofs/Invariants.antt`); the two
  answered by hand are the steps up a line of parents in `state` and `line_top`.

## Open goals and what is not claimed

No goal is open. What the contracts leave unsaid:

- **The order of `Reach`'s lists is `vault_lt`'s**, sorted with no repeats (point 11),
  but no contract says that it is the order of the reference's sets: the differential
  tests compare the lists in order with the Rust twin.
- **Parsing.** `is_name`, `IdentityKind::parse`, `parse_kind` and `IdentityTrust::parse`
  are their twins. `Identity::parse`, `Chain::parse` and `VaultId::parse` are proved to
  read back every well-formed text the crate writes (point 10), not what they make of
  any other text: that they refuse what the twin refuses, accept the spacing variants
  (`a>b`, tabs) and give the twin's error messages is differential-tested only.
  `OrgBuilder` has no functional contract.
- **Error messages** carry no contract; they are compared with the Rust twin's.

- **The credential half: what is left unsaid.** What `log_ref` is (eight bytes of the
  SHA-256 of a line, in hex; it calls `exo_hash_rt`'s proved `sha256`, but has no
  contract of its own). That `authenticate_line`
  walks the whole line of parents live (the store is not modelled, so a contract cannot
  name what the next `read` returns; `state` and `line_top`, over a list, do say it).
  The order of a `Listing`, and what `prune` removes from the store.
- **`from_json` is the twin's reader.** Point 14 proves that `from_json` reads back
  what `file_text` writes, not that its first reader (`read_written`) never changes an
  answer: `read_written` keeps only a credential whose own `to_json` is the input
  (less one final line feed), and on such a text `read_any` (the twin's reader, which
  allows whitespace after the object) gives the same credential, but that is
  differential-tested (every file text the tests make, its variants, cuts and changed
  bytes), not proved. `to_json` of a credential outside `js.Writable` (a time outside
  the years 0 to 9999, an id that is not `is_id`) has no contract.
- **Totality of the IO.** `DirStore`'s methods and `OsRandom::fill` are `#[partial]`
  (see "Totality" above), so `issue`, `exchange` and the rest over a `DirStore` or
  `OsRandom` are proved free of undefined behaviour, not to end.

## The `exo_hash` boundary

The twin calls `exo_hash` for SHA-256, hex and the constant-time comparison. This crate
calls the proved native crate instead, `//rt/crates/exo_hash:exo_hash_rt`, a shared base
crate that other streams' crates (`exo_tools`, `exo_write`, `exo_pack`, `exo_git`,
`exo_notes_gate`) already depend on, now that it is merged (`sha256`,
`hex_encode`, `hex_val`, `hex_decode_array`, `ct_eq`), so `token_hash` is SHA-256 by
contract (`exo_hash_rt`'s FIPS 180-4 proof). `specs/Token.antt` re-exports its hex
twins (`digit`, `hex`, `val`, `is_digit`, `all_digits`). Its proofs are not importable
from another crate, so `proofs/Token.antt` proves the two facts about `unhex` it needs.
The differential tests still compare `token_hash` with the Rust twin's on every token
they make and on every length from 0 to 299 bytes and on 100,000 bytes.

## Differences from the Rust twin

Behaviour is the Rust twin's unless listed here; the differential tests check it.

- `Chain::parse` cuts the text at each byte `>` and trims each part of ASCII
  whitespace byte by byte (`pieces`); `>` is one byte in UTF-8, so the parts are those
  of `text.split('>')`, and on ASCII `char::is_whitespace` is tab, line feed, vertical
  tab, form feed, carriage return and space, so the trimmed parts are those of `trim`.
  A part that is not ASCII after trimming might start or end with a non-ASCII space
  that `trim` would take off, so then the whole text is read again the reference's
  way (`parse_chars`). `Identity::parse` and `VaultId::parse` cut at the first byte `:`
  or `/` (`split_at_byte`), with `split_once` again if a slice is refused, which a
  text in UTF-8 never makes it do. `text` is built with `push_str`, not `format!`.
- `Display` and `FromStr` are not implemented: `Identity::text`, `Chain::text`,
  `VaultId::text` and `Error::message` give the same text as the Rust `to_string()`.
- `Error::Io` keeps the system's message as text (`{ context, message }`) where the
  twin keeps the `std::io::Error`, so `Error` stays `Clone`; `message()` prints the same.
- `Credential` has no `PartialEq` or `Clone`: `copy()` stands for `clone()`, and the
  tests compare credentials by their file text, which holds every field.
- `MAX_LIFETIME_SECONDS` is written as `315_360_000` (`3650 * 86_400`).
- `token_id` checks the 81 bytes by position where the twin strips `exg_` and splits at
  the first `_`; an id has no `_`, so the two agree on every text (differential test).
- `to_json` builds an `exo_json_rt` object and prints it with `to_string`, where the
  twin writes the text by hand; the key order and the escapes are the same (`\"`,
  `\\`, `\n`, `\r`, `\t`, `\b`, `\f` and `\u00xx` in lowercase hex), so the text
  is the same byte for byte (differential test).
- `from_json` reads a text with `exo_json_rt::parse` first (`read_written`, on the text
  less one final line feed) and keeps the credential only when that is exactly its
  `to_json`; any other text goes to
  the twin's reader (`read_any`), which takes and returns positions instead of a
  `Reader` struct. The answer is the twin's either way (see "Open goals").
- `format_rfc3339` uses `div_euclid`/`rem_euclid` where the twin divides by hand; both
  round down. For the years 0 to 9999 it writes the digits one by one (`stamp`) where
  the twin calls `format!`; the text is the same (differential test on 3,024 times).
- `parse_rfc3339` reads the fraction and the zone in `zone_offset`, and its two-digit
  reader is `exo_vault_rt`'s (`digit_at`, `two_digits`); both return `None` for the
  same texts as the twin's.
- `state` and `line_top` loop over `0..MAX_LEN + 1` as the twin does over `0..=MAX_LEN`.
- No derived `PartialEq`/`Ord`/`Clone`/`Hash` on the data types: `same_identity`,
  `same_vault`, `vault_lt` and `copy` are written out, so their contracts are plain.
- `Ceiling::ALL`/`NONE` are the functions `ceiling_all()`/`ceiling_none()`;
  `Chain::MAX_LEN` is the constant `MAX_LEN`; `VaultKind::parse` is `parse_kind`.
- `Org::agent` and `has_agent` take the first agent of a name; the builder keeps names
  unique, so this is the reference's lookup.

## Differential tests

`src/tests.rt` and `src/credential_tests.rt`, in the Rust dialect, with `test_deps` on
`//rust/crates/exo_access` (and `//rust/crates/exo_hash`, for the expected SHA-256 in
the ported tests).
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

- the parsers' byte-level steps (`separators_and_spaces_parse_as_in_the_rust_twin`):
  2,842 texts that put each of 21 spacings (every ASCII whitespace byte, Unicode
  spaces that `trim` takes off, characters that are not spaces, `é`, NUL) before,
  after and inside identities and vault ids, around `>`, and as whole parts, through
  `Identity::parse`, `VaultId::parse` and `Chain::parse` (value, `to_strings` and
  `actor`, or the error's code and message). A planted `is_space` without the vertical
  tab failed this test and no other;
- the round trips of point 10 (`texts_read_back_as_in_the_rust_twin`): every identity
  and vault id of the test texts, and every chain the 1,884 chain texts of up to three
  identities and the long ones give, read back from its `text`, compared with the twin's `to_strings`,
  `actor` and text, and `to_strings` joined with `" > "` is `text`; `IdentityTrust`
  through both crates.

For the credential half (`credential_tests.rt`):

- `format_rfc3339` on 3,024 times (every calendar edge, both ends of `i64`, and a fixed
  pseudo-random sample), `rfc3339_round_trip` on those of the years 0 to 9999 and
  `parse_rfc3339` giving `None` on the others, and `parse_rfc3339` on what it writes,
  on the twin's bad times, and on every cut and one-byte change of a time with a
  fraction and an offset;
- `is_id`, `token_id` and `token_hash` on the 52 hostile tokens, the bad ids, and 200
  tokens made by `format_token` from pseudo-random bytes (compared with the twin's
  `format_token`) with one byte changed; `token_hash` on 0 to 299 bytes and 100,000;
- `from_json` on about 2,400 file texts: the sample, its `serde` variants, the 89 bad
  files, every cut and every one-byte change, escapes of every kind and characters of
  every UTF-8 length: the same error, or credentials with the same `to_json`, fields,
  `log_ref`, `caller` (credential, trust and chain), `matches_token` against four tokens
  (the sample's own among them), and `is_live`/`is_prunable` at seven times;
- `check_expiry` and `exchange_expiry` on 19 × 19 × 2 edge pairs, `parse_duration` on
  32 texts (value or code and message);
- a script of 160 steps, run with four seeds over `MemStore` and once over `DirStore`
  against the twin's stores: issue, exchange, revoke, prune and files changed by hand,
  with the same random bytes and clock; after every step the file names and texts, the
  listing (credentials and the unreadable files' messages), `state` and `line_top` of
  every credential, `authenticate_line` of every token and `load` of every id are
  compared at five times; `authenticate` and `authenticate_line` of eleven tokens that
  must fail (another secret, cut, grown, upper case, another prefix, an id with no
  file) are compared at each step; at the end `matches_token` of every credential
  against every token. The script counts what succeeded and fails if it reached too
  little (more than 3 issued, 1 exchanged, 1 revoked, 0 pruned, 10 live states, 3
  lines through a parent, and 3 tokens matched).
- the disk tests run the twin's `DirStore` over the same directory and compare its
  answers: modes tightened on a write, a path-shaped id refused by `read`, `write`,
  `remove` and `load`, a store that cannot be read (`list_all`, `prune`, `load` and the
  unreadable files' messages); `OsRandom` of both fills empty, 32-byte and 100,000-byte
  buffers;
- the ported tests of tokens and parent lines ask the twin too: the good token, the 52
  hostile tokens and every cut of the good token through both crates' `authenticate`
  and `authenticate_line`, each against a store holding a real credential file for the
  id the good token names, with the hash of the very token tried (and, for the cuts,
  with the good token's hash too), so that only the token's shape refuses it; and the hand-made loop of parents and line of ten through both
  crates' `authenticate`, `authenticate_line`, `state` and `line_top` (over a twin
  `MemStore` holding the same files);
- `issue` with a random source that fails and one that repeats itself (an id already
  taken): the same refusals, and the same single file left;
- `exchange` of a parent expiring in 100 s, in two hours, never, and for an agent who
  may not act, revoked or not, at five times around its expiry: the same credential or
  the same refusal.

There are 59 tests. 29 for the access half: 18 for the reference's 19 access tests
(some merged or condensed; what a condensed test drops is covered by the differential
and property tests), the 2 of its `properties.rs`, and 9 differential ones. 30 for the credential half: the twin's
16 tests of `tests/credentials.rs` as 8 (its 10 store bodies run in one test over
`MemStore` and one over `DirStore`, which is also its disk test of the bodies, and its 6
others), its 5 other disk tests, its 3 time tests, its 6 hostile tests of tokens and
credential files, and 8 differential ones. The twin's hostile tests of names and of the
organisation are covered by `tests.rt`.

The tests that call the Rust twin are `#[unconfined]`: a Rust-dialect crate may do any
IO, so its callers must be allowed to.

## Library gaps met

None blocked the port. Worth knowing:

- A panic in a test of a plain-root crate prints nothing, not even `assert!`'s message
  (Rattle's `REFERENCE.md`, "A panic aborts"); `eprintln!` before an `assert!` shows
  what failed.
- A loop invariant of a generic function whose body sorts a `Vec<String>` must take the
  hidden `string-String-read-Hidden` instance first (`credential-list_all` in
  `proofs/Invariants.antt`), and a generic function's invariants take its generics.
- `grind` in a `let` with no type has nothing to check against; inline it where an
  argument's type supplies one.
- `Ok ()` cannot be written in a clause; write `Ok tt`.
- `as` is a reserved word in AnTT, so a pattern variable cannot be named `as`.
- A contract cannot see a derived `PartialEq` in a usable form without the derive
  shapes; writing the comparison out was simpler.
- Calling a Rust-dialect crate from a test needs `#[unconfined]` on the test and on every
  helper on the way.

## Size and build

| | Lines |
|---|---|
| Code (`src/*.rt` without tests) | 4,258 (`error`, `identity`, `lib`, `org`, `reach`, `vault_id` 2,061; the credential modules 2,197, `stored.rt` 741, `time.rt` 335) |
| Tests (`src/tests.rt`, `src/credential_tests.rt`) | 3,328 (1,192 and 2,136) |
| Specs (`specs/*.antt`) | 855 (`Texts.antt` 192, `Time.antt` 172, `Json.antt` 85) |
| Proofs (`proofs/*.antt`) | 2,249 (`Json.antt` 664, `Texts.antt` 211, `Time.antt` 209, `Order.antt` 201, `Bounds.antt` 126, `Calendar.antt` 60, answers in `Lib.antt`) |

The twin's credential half is 1,544 lines with its unit tests (`credential.rs` 497,
`store.rs` 304, `stored.rs` 404, `time.rs` 209, `token.rs` 130); the native one is
longer by the contracts and a reader written as functions of a position. (Until SHA-256,
hex and the comparison came from `exo_hash_rt`, it also held a copy of them, 269 lines.)

`bazel build //rt/crates/exo_access:exo_access_rt` took 86 s from scratch with the
Rattle library already proved (from the disk cache), 16 to 24 s after later edits, and
`bazel test //rt/crates/exo_access:exo_access_rt_test` 19 to 35 s; `.dev` checks take about
20 s. With the credential half, on a shared machine: a proved build 95 s, the proved test
45 s (the tests run in under 2 s), a `.dev` check about a minute. With the texts of
point 10, from the shared disk cache: a proved build 15 to 34 s, the proved test 23 s,
a `.dev` check 8 to 20 s. With points 11 and 12 and `exo_hash_rt`: a proved build about
15 s of Bazel time from the disk cache, a `.dev` check 6 to 20 s. With point 13: a
proved build 18 s of Bazel time, the proved test 24 s, a `.dev` check about 10 s. With
point 14 and `exo_json_rt`: a proved build 19 to 24 s of Bazel time, the proved test 27
to 31 s, a `.dev` check 10 to 60 s; about forty `.dev` checks from the first compile to
"passes its trial", most of them for the 13 answers of `read_written`. The
crate is well over the conventions' thousand lines. The clean split is the one the
twin's NOTES plan: the credential half (`token`, `time`, `stored`, `store`,
`credential`) as its own crate, depending on this one for `Chain`,
`Org` and `reach`; then `org` + `identity` + `vault_id` (the data) and `reach` (the
decision), if proofs grow slow.
