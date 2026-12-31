# exo_config

`exograph.toml`: a TOML reader, the typed configuration read from it, and the writer
side that `exograph init` uses. Ported from the reference's `src/store/config.rs` and
`src/store/init.rs`, and, for the TOML itself, from the `toml` crate the reference links
(`toml` 1.2.3 with `toml_parser` 1.1.7, `toml_datetime` 1.1.3, `toml_writer` 1.2.0 and
`serde` 1.0.230; no `preserve_order`). Depends on `exo_access` and `exo_write`. Std only.

## State

Done and tested: 41 unit tests and `tests/read.rs` pass under cargo with no warning.
`specs/` and `proofs/` are empty.

## What it reads

**The TOML layer reads all of TOML 1.1**, not a subset: it turned out that the error text
of a refused file depends on the whole grammar, so the reader is a port of `toml_parser`'s
three passes rather than a smaller reader of its own.

- Keys: bare, basic-quoted, literal-quoted, dotted. Tables `[a.b]`, arrays of tables
  `[[a]]`, inline tables (with the 1.1 trailing comma and line ends), arrays.
- Values: the four string forms with every escape (`\e` and `\xHH` of 1.1 included),
  integers in decimal, hex, octal and binary with `_`, floats with `inf` and `nan`,
  booleans, the four date and time forms.
- Refused with the reference's message, line and column: every redefinition (a key twice,
  a table twice, a dotted key into a value, an inline table extended, an array of tables
  over a static array), bad escapes, control characters, bad UTF-8 scalar escapes,
  leading zeros, `_` in the wrong place, numbers out of range, unclosed strings, arrays
  and tables, and nesting deeper than 80 (`DEPTH_LIMIT`, the `toml` crate's own limit).
- Only the first error is reported, as the reference reports only the first; the reader
  returns at it. Where `toml_parser` recovers silently so that a later pass reports
  (a table header with no key becomes "unquoted keys cannot be empty"), this does too.
- An error renders as `toml` renders it:
  `TOML parse error at line L, column C\n  |\nL | <the line>\n  | ^^^\n<message>\n`.
  `Config::parse` wraps it as `config: exograph.toml: <that>`.

**The typed layer** reads what the reference's `serde` derive reads, by hand:

| Key | Type | Default |
|---|---|---|
| `schema` | integer, must be 2 | required |
| `organisation` | string | required |
| `principal` | string | refused by name (schema 1) |
| `vault` | any value | refused by name when present |
| `[index] max_text_bytes` | integer | 2,097,152 |
| `[fetch] poll_seconds` | integer | 90 |
| `[hosted] commit_seconds` | integer | 30 |
| `[[repo]]` `url`, `refs`, `id` | string, strings, string | `refs = ["HEAD"]`, `id` from `url` |
| `[people.<name>]` `teams` | strings | `[]` |
| `[agents.<name>]` `kind`, `owner`, `teams`, `ceiling`, `model`, `harness` | | `kind = "ai"` |
| `[legacy]` `<name> = "<kind>"` | strings | none |

Unknown keys are errors at every level, with serde's wording (`unknown field \`x\`,
expected \`a\` or \`b\`` / `expected one of ...`). The corners of the derive are kept:
the positional array form of a struct (`invalid length N, expected struct X with M
elements`; `[]` is a `RawPerson` because `teams` has a default), a datetime seen as a map
with the key `$__toml_private_datetime`, `invalid type: X, expected Y`, `invalid value:
integer`, the `i128`/`u128` forms, `integer number overflowed`, `floating-point number
overflowed`. When the typed read fails but the file is a table whose `schema` is an
integer other than 2, the answer is about the schema (`schema = 1` is the withdrawn
text; any other `schema = N is not supported; this binary reads schema = 2`).

Validation after the read is the reference's, in its order, with its messages: names,
repository ids and their collisions, owners, teams, ceilings, the identities
(`check_identities`), then the organisation is built through `exo_access::OrgBuilder`.

**The writer**: `NewRoot::config_text` (the file `init` writes), `toml_string`
(`toml_writer`'s default string: plain, then literal, multi-line basic, multi-line
literal, as it chooses), `repo_url`, `write_config` (creates the directory, refuses to
replace a file), `default_root`, `login_name`, `name_from_login`.

## Agreement with the reference

An oracle outside the tree
(`/private/tmp/claude-501/s/451289566283/scratchpad/exo_config_work/harness`) links `toml`
1.2.3 and a copy of the reference's config code, and runs this crate beside them. The last
run (seed 20261219):

| Set | Documents | TOML layer: both accept / both refuse, same text | Typed layer: both accept / both refuse, same text | Disagree |
|---|---|---|---|---|
| seeds: 307 from the repository's sources, tests and docs, 394 by hand | 701 | 376 / 325 | 97 / 604 | 0 |
| deep and long (nesting 79, 80, 81, 82, 200, 5000) | 133 | 55 / 78 | 0 / 133 | 0 |
| built configurations | 200,000 | 127,064 / 72,936 | 3,491 / 196,509 | 0 |
| built, then mutated | 200,000 | 35,447 / 164,553 | 349 / 199,651 | 0 |
| mutated seeds | 400,000 | 74,224 / 325,776 | 6,122 / 393,878 | 0 |
| generated from the grammar | 100,000 | 2,189 / 97,811 | 0 / 100,000 | 0 |
| **all** | **900,834** | **0 disagreements** | **0 disagreements** | |

"Agree" at the TOML layer means the same accept or refuse, the same parsed value, and for
a refusal the same rendered text (so the same line and column). At the typed layer it
means the same `Config` or the same error text. The writer was checked 200,000 times
(`toml_string` and `config_text` against the reference's): 0 disagreements. An earlier
TOML-only run of 1,250,558 documents also had none.

`src/testdata/reference_cases.txt` holds 507 of those documents with the reference's
answers (written by the harness's `record` mode); `the_reference_cases` replays them, so
the agreement is checked without the harness.

Eleven of its typed answers, all about a refused `[[repo]]` table, are no longer the
tag's: they are what the original says since #339 (difference 8). On 2026-12-23 each of
the file's 225 refusals was asked again of the original built from `main`, as `exograph
credential list` on a root with that document; those eleven were the only ones that had
changed, and the file holds the new text.

## Layout: several crates in one

About 5,800 lines without tests, where the conventions ask for about 1,000. It splits
along the passes, each depending only on those above it:

| Would-be crate | Modules | Lines | IO |
|---|---|---|---|
| toml text | `error`, `lexer`, `events` | 1,445 | none |
| toml values | `strings`, `scalar`, `datetime`, `value` | 1,604 | none |
| toml document | `document`, `plain` | 577 | none |
| config | `raw`, `config` | 1,271 | `Config::load` reads one file |
| init | `init` | 326 | writes one file, reads the environment |
| edit | `edit` | 530 | replaces one file under the root's write lock |

## Public API

```
parse_toml(&str) -> Result<Table, TomlError>          // TomlError::{message, span, line_column, render}
Config::load(root_dir) / Config::parse(text) -> exo_access::Result<Config>
Config::read(root_dir) -> exo_access::Result<String>   // the file's text; load is parse(read)
Config { principal, max_text_bytes, poll_seconds, commit_seconds, repos, people, agents, legacy, org }
Config::{teams, teams_of, is_member, repo, write_config() -> exo_write::Config}
RepoConfig { id, url, refs }::clone_url(root_dir)   PersonConfig { teams }
AgentConfig { kind, owner, teams, ceiling, model, harness }
is_agent_name, is_local_path, repo_id_from_url, validate_repo_id
init::{NewRoot{organisation, person, agents, repos}::config_text, toml_string, repo_url,
       write_config, default_root, default_root_from, login_name, name_from_login}
edit::{add(root_dir, &RepoConfig, random), remove(root_dir, id, random) -> RepoConfig,
       table, with_blank_line, without_table, refuse_duplicate, shown_id, shown_url, as_typed,
       is_http, refuse_query, has_password, without_userinfo, git_decodes, local_dir}
```

## Deliberate differences

1. `AgentConfig::ceiling` is `exo_access::Ceiling`, not a `BTreeSet<VaultKind>`.
2. `Config` has `org` (the organisation as the access rules read it) and
   `write_config()`, so it feeds `exo_access` and `exo_write` directly.
3. Errors are `exo_access::Error`; the texts are the reference's.
4. `RawConfig::vault` is a bool ("was there"); the value was only ever checked and
   refused.
5. The reader stops at the first error instead of collecting errors and reporting the
   first: same text.
6. A datetime is kept as a validated value only; nothing in the config is a datetime.
7. `default_root_from` is public, so the default root can be tested without the
   environment.
8. **What is said of a refused `[[repo]]` table is the original's since #339, not the
   tag's.** The message names the table by an `id` the owner wrote (`repository
   "acme/pay": ...`), else by its place (`[[repo]] table 2 of the file: ...`), and never
   quotes the URL or an id made from it: either can hold a password or a token, and
   `status` and logs show these messages. An id the owner wrote is shown as written
   when it is usable, also where they wrote an scp-like URL there (`git@h:x/y` passes
   for an id; a URL with `://` has an empty segment and does not). This holds for what
   `Config::parse` says of a table's id and its refs. A message that begins
   `exograph.toml: TOML parse error` still shows the line it is about, URL and all, as
   in the original: a fault of syntax, and a key or a value that the tables do not take
   (a `url` that is a list, a misspelt key in an inline table). The tag said `repository id "h/a/b" is
   configured twice` and `cannot derive a repository id from "<url>": ...`.
   `repo_id_from_url` by itself says `cannot derive a repository id from its url: ...`;
   `validate_repo_id` still quotes the id it was given. `Config::load` reads through
   `Config::read`, which opens without waiting and refuses what is not a regular file
   (`read <path>: it is not a regular file`), where the tag would wait at a named pipe
   for a writer. `tests/read.rs` (cargo only: it starts `mkfifo`) checks the pipe, and
   the case `config-is-a-pipe` of `//rattle/crates/exograph:exograph_rt_vs_rust` checks it
   for the program Bazel builds from this crate: `credential list`, `call`, `sync` and
   `serve`.
9. **An `exograph.toml` that exists is changed, and `init`'s comment says how (#352).**
   The tag wrote a config once, in `init`; the original has `exograph repo add` and
   `remove` since its #503, and `edit.rs` is its `src/store/edit.rs` without the part
   that asks git (`exo_cli::repo`, its difference 18). The file is the owner's: an
   entry is added as text at the end, or its table is cut out with the comments
   inside it, and everything else stays byte for byte, line endings included. The
   result must parse to the old config with exactly that change, or the file is left
   and the owner is told to edit it. It replaces the file by a rename under the
   root's write lock, with the mode and the owner of the old file, through a link if
   the file is one, after a last look that the file is still the text that was read
   (`a_file_saved_while_the_command_runs_is_left_as_it_was_saved`, a test the original
   has not: the test's random source saves the file when the name of the temporary
   file is asked for).
   That the owner and the group are kept is not tested, here or in the original: a
   test would need a second account. When the system's random source fails, the
   refusal is the write crate's (`the system's random source failed: ...`) where the
   original says `make a temporary name: ...`.
   What `repo` prints of a URL or an id never holds a query or a password
   (`shown_url`, `shown_id`). The comment `init` writes above the `[[repo]]` tables
   names the command, as the original's does now; the fixtures that show a new
   `exograph.toml` are marked with this number.

## std APIs

`BTreeMap`, `String`/`str`/`char` methods, `i64`/`u64`/`i128`/`u128` `from_str_radix`
and `FromStr`, `f64` `FromStr` and `Display`, `fs::{read_to_string, create_dir_all,
OpenOptions with create_new, canonicalize}`, `env::{var, var_os, home_dir}`, `Path`.
Each was found in Rattle's library. So were those of `Config::read`: `OpenOptions::read`,
`os::unix::fs::OpenOptionsExt::custom_flags` (`library/std/src/fs/options.rt`),
`File::metadata`, `Metadata::is_file`, `io::Read::read_to_string`, `io::Error::other`
and `env::consts::OS`. Neither std names `O_NONBLOCK`, so `open_nonblocking` picks the
number by `OS` at run time: 0o4000 on Linux and Android, 4 elsewhere (macOS and the
BSDs). That is right for the targets exograph is built for (x86-64 and aarch64, Linux
and macOS). Linux on mips, sparc, alpha and parisc numbers the flag otherwise, and
there the pipe would be waited at, as at the tag; a port to one of them must add its
number. It is behind `#[cfg(unix)]`, which the dialect takes as true. `edit` adds
`fs::{canonicalize, metadata, rename, remove_file}`, `io::Write::write_all`,
`File::{metadata, set_permissions, sync_all}`, `Metadata::permissions`,
`os::unix::fs::MetadataExt::{uid, gid}` and `os::unix::fs::fchown`, all found too (the
crate's Bazel test runs its tests). `%` is used
rather than `is_multiple_of` (which exists too,
`library/core/src/num/unsigned/dividing.rt:143`). `Debug for str` (`{:?}`), once
listed here as not found, exists as `impl Debug for &str`
(`library/std/src/fmt.rt:330`; corrected 2026-12-19).

No recursion: the event parser and the document builder keep their own stacks, and
`plain::check_item` walks with a list. Sizes from the input go through `checked_*` or
`saturating_*`.

## Properties to prove first

1. **Totality**: `parse_toml` and `Config::parse` return for every `&str` and never
   panic (`hostile_input_is_refused_or_read` and the oracle's 900,834 documents test it).
2. **The error is inside the document**: `span.start <= span.end <= text.len()`, both on
   character boundaries, so `render` cannot slice out of range.
3. **Depth**: no accepted document nests deeper than 80, and the reader's stacks are
   bounded by `min(depth, 80) + 1`.
4. **The writer round-trips**: for every `s`, `parse_toml("a = " + toml_string(s))` is
   the table `{a: s}`.
5. **`init` writes what `load` reads**: for every `NewRoot` whose `config_text` is `Ok`,
   `Config::parse` of the text is `Ok`, with that organisation, that person, those agents
   owned by the person, and those repositories in order.
6. **A parsed `Config` has an organisation**: `Config::parse(text) = Ok(c)` implies every
   agent's owner is a person or a team of `c`, so `reach` is defined for every identity
   of `c`.
