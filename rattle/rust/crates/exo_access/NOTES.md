# exo_access

Identities, chains, vault ids, who reaches which vault (contract 7.1 to 7.3), and the
bearer tokens of the hosted server (7.4). Ported from `src/access/` of the Rust reference
(`identity.rs`, `vault_id.rs`, `reach.rs`, `credential.rs`, `tests.rs`), with the access
part of `src/store/config.rs`. Depends on `exo_hash` only.

## Done

- `identity.rs`: `is_name` (the reference's `is_agent_name`), `IdentityKind`, `Identity`,
  `Chain`, `IdentityTrust`, `Caller`. Same accepted inputs and messages.
- `vault_id.rs`: `VaultKind`, `VaultId`. Same.
- `org.rs`: `Org`, the `[people]` and `[agents]` tables as the access rules need them,
  built through `OrgBuilder`, which applies the reference's checks for those tables
  (`Config::parse`, `team_list`, `check_identities`) with the same messages.
- `reach.rs`: `owner_of`, `may_act_for`, `reach`, `default_write_vault`,
  `caller_from_flags`, `caller_from_agent_flag`, and the decision as two pure functions,
  `may_read` and `may_write`. No file, no clock, no randomness.
- `token.rs`: the token format, `token_id`, `token_hash`, `same_hash` (over
  `exo_hash::ct_eq`), the `RandomSource` trait and `OsRandom`.
- `stored.rs`: the credential file's JSON, written byte for byte as the reference writes
  it and read by a parser for exactly that shape.
- `time.rs`: `format_rfc3339` and `parse_rfc3339` from `src/util.rs`.
- `credential.rs`: `load`, `list`, `list_all`, `issue`, `revoke`, `authenticate`,
  `authenticate_line`, `line_top`, `state`, `exchange`, `prune`, `parse_duration`, over a
  `CredentialStore` and a `RandomSource`; every function takes `now`.
- `store.rs`: `CredentialStore`, `DirStore` (`<root>/credentials/`, directory 0700,
  files 0600, written through a temporary file and a rename) and `MemStore`.
- 55 tests; `cargo test -p exo_access` and `cargo clippy -p exo_access --all-targets`
  are clean. Every test of `src/access/tests.rs` (17) and of `credential.rs` (14) is
  ported; the credential ones run over `MemStore` and again over files.

## Not done

- Not compiled by Rattle (no builder yet); no contracts, `specs/` and `proofs/` are empty.
- **No TOML.** The config crate parses `exograph.toml` and calls
  `OrgBuilder::person(name, teams)` and `OrgBuilder::agent(name, owner, teams, ceiling)`
  once per table, then `finish()`. Left with that crate: the file's other keys, unknown
  keys, `kind`/`model`/`harness` of an agent (they decide no access), and reading a
  schema-1 file as schema 2 (its principal the only person, every agent owned by
  `person:<principal>`, and what `--agent` means there).
- `[people]` and `[agents]` are read again on every hosted request (7.4); the server does
  that by building a new `Org`.
- The hosted server's own rules are not here, as they are not in `src/access` either:
  the 401 answer and its 100 ms, the limiter, sessions, the counts of exchanges.
- `Root` (`root.dir()`, `root.vault_dir()`, `root.config`): callers pass a `DirStore`
  and an `Org` instead.
- The reference's doc test in `mod.rs` (it parses TOML); `access.rs` covers the same.
- No clock: `now_unix` stays with the caller.

## Public API

```
pub enum Error { InvalidArgument { field, message }, NotFound, Refused, Io { context, source }, Config, Internal }
  Error::{invalid, not_found, refused, io, config, internal}; code(&self) -> &'static str; Display
pub type Result<T>

pub fn is_name(name: &str) -> bool
pub enum IdentityKind { Person, Agent, Team }      // as_str, parse
pub struct Identity                                 // new, person, agent, team, parse, kind, name, is_*; Display, FromStr, Ord
pub struct Chain                                    // MAX_LEN = 8; new, of, parse, then, prefix, identities, actor,
                                                    // for_whom, delegates, len, is_empty, to_strings; Display, FromStr
pub enum IdentityTrust { Credential, Local }        // as_str, parse; Display
pub struct Caller { chain, trust, credential: Option<String> }   // local(chain), actor()

pub enum VaultKind { Org, Team, Person, Agent }     // ALL, as_str, parse; Display
pub struct VaultId                                  // org, new, team, person, agent, parse, kind, name; Display, FromStr, Ord

pub struct Ceiling                                  // ALL, NONE, allows(kind), insert(kind) -> bool
pub struct OrgBuilder                               // new, person(name, &[&str]), agent(name, Option<&str>, &[&str], Option<&[&str]>), finish
pub struct Org                                      // people, agents, person, has_person, agent, team_names, teams_of, is_member
pub struct PersonEntry / AgentEntry                 // name, teams; owner, ceiling

pub struct Reach                                    // read(), write() -> &[VaultId]; can_read, can_write, is_empty, is_subset
pub fn owner_of(&Org, agent: &str) -> Result<Identity>
pub fn may_act_for(&Org, agent: &str, first: &Identity) -> Result<bool>
pub fn reach(&Org, &Chain) -> Result<Reach>
pub fn may_read(&Org, &Chain, &VaultId) -> bool     // the decision
pub fn may_write(&Org, &Chain, &VaultId) -> bool
pub fn default_write_vault(&Chain) -> VaultId
pub fn caller_from_flags(&Org, as_: &str, for_: Option<&str>) -> Result<Caller>
pub fn caller_from_agent_flag(&Org, name: &str) -> Result<Caller>

token::{TOKEN_PREFIX, ID_LEN, ID_BYTES, SECRET_BYTES, TOKEN_LEN}
token::{is_id, token_id, token_hash, same_hash, format_token, new_token}
pub trait RandomSource { fn fill(&mut self, bytes: &mut [u8]) -> Result<()>; }
pub struct OsRandom

pub trait CredentialStore { read(&self, id) -> Result<Option<String>>; write(&mut self, id, text, create);
                            names(&self) -> Result<Vec<String>>; remove(&mut self, id) -> Result<bool>; describe(&self, id) -> String }
pub struct DirStore                                 // new(root_dir), with_vault(root_dir, vault_dir), dir()
pub struct MemStore                                 // new, plant(name, text), len, is_empty
pub fn credentials_dir(root_dir: &Path) -> PathBuf

stored::to_json(&Credential) -> String
stored::from_json(&str) -> Result<Credential, &'static str>
pub fn format_rfc3339(unix: i64) -> String
pub fn parse_rfc3339(&str) -> Option<i64>

pub struct Credential { id, chain, created, expires, revoked, parent, (token hash) }   // caller, log_ref, is_live, matches_token
pub struct Issued { credential, token }
pub struct Listing { credentials, unreadable: Vec<Error> }
credential::{EXCHANGE_SECONDS, PRUNE_AFTER_SECONDS, MAX_LIFETIME_SECONDS}
credential::load(&S, id) -> Result<Option<Credential>>
credential::list(&S) / list_all(&S)
credential::issue(&mut S, &mut R, &Org, Chain, expires: Option<i64>, now) -> Result<Issued>
credential::revoke(&mut S, id, now) -> Result<Credential>
credential::authenticate(&S, token, now) -> Option<Credential>
credential::authenticate_line(&S, token, now) -> Option<(Credential, String)>
credential::line_top(all: &[Credential], &Credential, now) -> Option<&str>
credential::state(all: &[Credential], &Credential, now) -> &'static str
credential::exchange(&mut S, &mut R, &Org, parent: &Credential, agent: &str, now) -> Result<Issued>
credential::prune(&mut S, now) -> Result<usize>
credential::parse_duration(&str) -> Result<i64>
credential::{check_expiry, exchange_expiry, is_prunable}       // the rules of issue, exchange and prune on their own
```

## Random bytes

The reference calls the `getrandom` crate. What was found:

- **Rattle has the system call.** `std::os::linux::getrandom(buffer: &mut [u8], flags: u32)
  -> isize` (`rattle/library/std/src/os/linux.rt:2584`; it requires a buffer that is not
  empty). `RandomState::new` and the DNS client use it, retrying when interrupted
  (`collections/hash_map/random_state.rt`, `net/dns/exchange.rt`). There is no `getrandom`
  crate and no safe wrapper that fills a buffer.
- **cargo does not have it.** `std::os::linux::getrandom` is not in Rust's `std`, and a
  crate here must build with both toolchains and may not use `cfg` in a file that will
  carry contracts. So `OsRandom` reads `/dev/urandom` through `std::fs::File`, looping
  over short and interrupted reads. It is the only code that asks for random bytes, and
  everything else takes a `RandomSource`.
- **The threat model and `/dev/urandom`.** `docs/THREAT_MODEL_DETAILS.md` (line 246, and
  `THREAT_MODEL.md` line 36) says the process "never holds, tries to open or is sent a
  special file, such as its own memory in `/proc` or most devices. No proof checks that,
  and any path can be a link to one." `/dev/urandom` is a device, so it falls under that
  sentence unless it is one of the exceptions "most" leaves room for. The model's claim,
  `x86-model/x86-user/docs/CLAIM.md` (U1 and "The kinds for U1"), lists the descriptor
  kinds it covers, and they include "`/dev/null`, `zero`, `full`, `random`, `urandom` and
  `kmsg`". By that list, opening `/dev/urandom` is inside the model. This is a reading of
  the claim's list, not a sentence in the threat model that names the file; ask the
  Rattle authors before leaning on it. The second half of the sentence still applies:
  the path could be a link to another special file, and no proof checks that.
- **Do this when the crate becomes `.rt`:** replace the body of `OsRandom::fill` with a
  loop over `std::os::linux::getrandom(&mut bytes[filled..], 0)`. It names no path and
  opens no descriptor (`specs/System/Files.antt` puts `getrandom` under `no_file`), so
  the question above goes away. Keep the empty-buffer case out of the call, and note
  CLAIM.md's "No two threads use one state of `getrandom` at the same time".

## Differences from the Rust reference

Behaviour is the reference's unless listed here.

- **`Config` is `Org`, built without TOML.** `reach(&Org, &Chain)` and the rest take the
  organisation where the reference takes `&Config`. `OrgBuilder` adds one message the
  reference has no need of, `[people.x] is given twice` (TOML refuses a table given
  twice before `Config::parse` sees it).
- **`Reach` holds two sorted lists, not two `BTreeSet`s.** `read()` and `write()` return
  slices in the same order the sets iterate in (kind, then name). `Ceiling` is four
  booleans, not a `BTreeSet<VaultKind>`.
- **Credential functions take a store and a random source**, not a `Root` or a path:
  `issue(&mut store, &mut random, &org, ..)`. `line_top` takes the listing as a slice
  where the reference takes a `HashMap` (Rattle's `HashMap::new` has a fixed seed, and a
  line is at most nine credentials long).
- **Why a file is not a credential is worded differently.** `load` says
  `<path> is not a credential: <reason>` with this crate's reason (`an unknown key`,
  `v is not 1`, ...) where the reference gives `serde_json`'s message or none. The set
  of files accepted is meant to be the same: one object, the eight keys, no unknown or
  repeated key, `null` allowed for `expires`, `parent` and `revoked`, `v` an unsigned
  integer equal to 1, full JSON string escapes, nothing after the object. **Not checked
  against `serde_json` by running both**; the cases are in `tests/hostile.rs`.
- **`exchange` near the end of time.** `now + EXCHANGE_SECONDS` overflows in the
  reference (a panic) when `now` is within an hour of `i64::MAX`; here it is `refused`,
  `the credential expires now`.
- **`Issued`'s `Debug` leaves the token out.** The reference derives it, token included.
- **`issue` asks for random bytes before it creates `credentials/`**; the reference
  creates the directory first. Only which error comes first can differ, when both fail.
- **`DirStore` checks the id itself** (`read`, `write`, `remove` take nothing but twelve
  lowercase hex digits), as well as `load` doing so. `revoke` of an id that is not one is
  `not_found`, as in the reference.
- **No `cfg(unix)`.** The modes are set unconditionally through `std::os::unix`; the
  reference skips them off Unix.
- `Chain::prefix(n)` is new (the reference's tests slice `identities()` instead).
  `Credential::matches_token`, `check_expiry`, `exchange_expiry`, `is_prunable`,
  `format_token` and `new_token` are the reference's logic given names, so they can carry
  contracts. `Error` has only the six variants this crate returns.
- Kept on purpose: `state` calls the ninth credential of a line `revoked` and
  `authenticate_line` refuses it, while `line_top` still names its top (the reference's
  three loops differ by one step; a line that long can only be made by hand). A name may
  hold capital letters after its first character (`aB`), as `is_agent_name` allows.

## std APIs

Checked by grep in `rattle/library/{core,alloc,std}/src`.

Written here instead, although Rattle's library has them (corrected 2026-12-19, checked
with `grep -R`; The earlier search missed them because most of `library/{core,alloc,std}/src` is symbolic links into `library/third_party/*/` (a plain `grep -r` skips those; see CONVENTIONS.md). The hand-written code works and stays; it may switch to
the library's methods):

- `i64::div_euclid`, `rem_euclid` (`library/core/src/num/signed/dividing.rt:95, 108`):
  `format_rfc3339` divides and corrects a negative remainder by hand.
- `char::from_u32`, `char::encode_utf8` (`library/core/src/char.rt:22, 150`): `stored.rs`
  writes the UTF-8 bytes of a `\u` escape itself (`push_utf8`).
- `str::bytes` (`library/core/src/str/chars.rt:20`): loops go over `as_bytes()`.
- `Vec<u8> -> [u8; N]` by `try_into` (`impl TryFrom<Vec<T>> for [T; N]`,
  `library/alloc/src/vec.rt:636`): `exo_hash::hex_decode_array` is used.
- `std::os::linux::getrandom` exists in Rattle and not in Rust; see Random bytes.

Used and found: `str::{as_bytes, split_once, split, strip_prefix, strip_suffix, trim,
chars, len, is_empty}`, `String::{from, from_utf8, with_capacity, push, push_str}`,
`Vec::{with_capacity, push, insert, remove, clone, sort}`, slice `first`, `matches!`,
`format!`, `write!`, `Range::contains`, `u8::{is_ascii_digit, is_ascii_lowercase,
is_ascii_alphanumeric, to_ascii_lowercase}`, `i64::{checked_add, checked_mul,
saturating_add}`, `u32::{checked_add, checked_mul}`, `usize::{checked_add,
saturating_add}`, `fmt::Display`, `str::FromStr`, `fs::{File::open, read_to_string,
read_dir, remove_file, rename, metadata, set_permissions, DirBuilder, OpenOptions,
Permissions}`, `DirEntry::file_name`, `OsString::into_string`,
`os::unix::fs::{DirBuilderExt, OpenOptionsExt, MetadataExt::mode,
PermissionsExt::from_mode}`, `io::{Read::read, Write::write_all}`, `File::sync_all`
(`&mut self` in Rattle, `&self` in Rust; the binding is `mut` for both),
`io::ErrorKind::{NotFound, AlreadyExists, Interrupted}`, `Path::{join, exists,
starts_with, display, to_path_buf}`.

Not checked: that `str::trim` uses the same White_Space set as Rust (it decides which
`--for` and `--expires` texts are accepted with odd spaces around them); that `{:04}` of
a negative year prints as Rust does (no stored time has one); and the wider `std` the
tests use (`collect`, `sort_by`, `rsplit`, `repeat`, closures, `Cell`, `env::temp_dir`,
`process::id`).

The lints allowed at the top of `lib.rs` are clippy's preferences for iterator chains;
Rattle erases lint attributes.

## Properties worth proving first

1. **The reach is all an answer may hold.** `may_read org chain v ≡ true` exactly when
   `reach org chain ≡ Ok r` and `v ∈ r.read`. The tools filter note rows by `may_read`
   (or by `Reach::can_read` of one `reach` per request), so "an answer only contains
   lines from vaults the caller may see" becomes: every line in the answer has a vault
   `v` with `can_read r v`. `can_read` is a linear search over a list, so its contract is
   `result ≡ (v ∈ r.read)`.
2. **Write is within read.** For every `Ok r`, `r.write ⊆ r.read` (`Reach::add` and
   `keep_kinds` keep it), so `may_write → may_read`.
3. **Reach never grows along a chain.** `reach org (c.then a) ≡ Ok r'` and
   `reach org c ≡ Ok r` give `r' ⊆ r`; and a refused chain stays refused when it grows.
   The loop over `delegates` only filters.
4. **What the first identity bounds.** `person/P ∈ r.read` only when the chain starts
   with `person:P`; `agent/A ∈ r.write` only when it starts with `agent:A`; the vault of
   a suspended agent is in no reach. These are the confidentiality statements of 7.1 and
   7.3, and `tests/properties.rs` checks them over every chain of up to three identities.
5. **Type invariants.** A `Chain` holds 1 to 8 identities, no team, agents after the
   first, none twice (so `actor`, `for_whom` and `delegates` never index out of range).
   An `Identity` and a named `VaultId` hold a name with `is_name`. A `Reach`'s lists are
   sorted without repeats. An `Org`'s lists are sorted by name without repeats.
6. **A token's id is a safe file name.** `token_id t ≡ Some id → is_id id`, and `is_id id`
   means twelve bytes of `0-9a-f`: no `/`, no `.`. With `load` and `DirStore` taking only
   such ids, no token makes the server read a path outside `credentials/`.
7. **Authentication fails closed.** `authenticate store t now ≡ Some c` implies
   `sha256 t ≡ c.token_sha256`, `c.is_live now`, and every parent up the line is present
   and live; the walk ends within `Chain::MAX_LEN` steps. With SHA-256 uninterpreted,
   that is "only the holder of a token whose hash is stored gets its chain".
8. **The stored form round-trips.** `from_json (to_json c) ≡ Ok c` for every credential
   whose times are within years 0 to 9999; and `parse_rfc3339 (format_rfc3339 t) ≡ Some t`
   on that range. `from_json` is total and never panics on any text.
9. **No panic, total.** Every function here on any input; the loops are over slices or
   bounded by a constant (`MAX_LEN`, four hex digits, 1000 reads).
10. **Lifetimes.** `issue` accepts `expires` only in `(now, now + MAX_LIFETIME_SECONDS]`;
    `exchange_expiry p now ≡ Some e → now < e ≤ now + 3600 ∧ (p ≡ Some at → e ≤ at)`:
    a child never outlives its parent, which is what lets `prune` remove expired
    children without leaving a live credential that names one.

Constant time for `same_hash` is a property of the generated code (see `exo_hash`).

## Size and where to split

5,524 lines: 2,870 before tests (with doc comments), 2,654 of tests. That is over the
thousand the conventions ask for, and the split is clean, because the dependency runs
one way:

- **`exo_access`** keeps `error`, `identity`, `vault_id`, `org`, `reach` (1,403 lines):
  the pure decision, and the first thing to prove.
- **`exo_credential`** takes `token`, `stored`, `time`, `store`, `credential` (1,467
  lines) and depends on `exo_access` for `Chain`, `Caller`, `Org`, `reach` and `Error`.
  `time.rs` should move to a shared crate when a second crate needs RFC 3339.

It was left as one crate because the task named one; nothing but `lib.rs` and the `use`
lines changes when it is split. If `exo_json` is taken as a dependency later,
`stored.rs` can shrink to the field checks (its own parser is 250 lines).
