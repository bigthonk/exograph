# Config schema 1 and its tool file are withdrawn before the first release

- Date: 2026-12-11
- Decided by: the owner, on three cuts put to him the same day
- Status: in effect

## Decision

The owner was shown that the server is about 39,900 lines of Rust, and three possible
cuts:

- (a) "Put the code half behind a build feature or a separate crate";
- (b) "Drop schema 1 and contract v1. An unreleased 0.1.0 carries two config schemas,
  two tool contracts and two author-record versions";
- (c) "Thin the note_append tests, which cover the same 1,400 lines at four levels with
  5,700 lines of tests".

The owner's words: "Yeah, I guess you can drop the schema contract. That all makes
sense, except for putting the code half. I don't want to do that. I want this to all
roll together as one capability."

1. **Config schema 1 and its tool file are withdrawn before the first release.**
2. **The `note_append` tests are thinned.**
3. **The code-repository half is not split off or made optional.** Memory and code
   stay one capability.

## How the withdrawal was carried out

The owner's words name the schema and the contract and nothing finer. This section is
the implementation's reading of them, not his words.

- **`schema = 1` is refused.** The crate is at 0.1.0 and was never released, so nothing
  is deprecated first. `sync`, `serve`, `call` and `credential` print this line on
  standard error and exit with 1 (`call` also prints the error body). The root is not
  read as schema 2, is not converted, and nothing is created in it:

  ```
  exograph: config: schema = 1 was withdrawn before the first release; this binary reads schema = 2. docs/decisions/2026-12-11-schema-1-withdrawn.md says how to convert a root
  ```

- **`docs/contract/tools-v1.json` is deleted.** `tools/list` serves the schemas of
  `docs/contract/tools-v2.json`, which is unchanged.
- **`--agent <name>` stays,** as the alias for `--as agent:<name>` that row 30 of the
  contract's table 7.8 gives it on a schema-2 root. Its schema-1 meaning,
  `--as agent:<name> --for person:<principal>`, went with the schema.
- **Version 1 author records are still read.** A vault that began on a schema-1 root
  can hold them, and the stamps on its lines name their ids. No answer changes for
  one, and row 31 stands.
- **Every test builds a schema-2 root.** The tests that existed only for schema 1 are
  deleted.
- **A schema-2 root answers as before.** Three sets of recorded answers (1,548, 2,637
  and 4,105 files; tool calls, stdio sessions, writes and, in the second, hosted mode)
  were made with the binary built before the change and again after it, on 2026-12-11
  and 2026-12-12. They are identical byte for byte, but for one file that holds the
  usage text.
- **Some messages changed** for a command line or a file the server refuses. The exit
  codes did not.
  - The usage text says `--agent <name> means --as agent:<name>.` where it had three
    lines on the flag.
  - `schema = 3`, or any number but 1 and 2, is answered
    `schema = 3 is not supported; this binary reads schema = 2`. The message named both
    schemas before. A negative number, or one past 32 bits, now gets it too, where it
    got a TOML parse error.
  - A file of another schema that also holds an unknown key is answered about its
    schema, where it got a TOML parse error about the key.
  - A schema-2 file with a `[vault]` table or a `vault` key, whatever it holds:
    `[vault] is not a key of schema = 2: vaults live under vaults/ (contract 7.2)`.
    Before, only `path = "<text>"` under `[vault]` got that message, and anything else
    a TOML parse error.
  - Unchanged, for a file converted by half:
    `principal is not a key of schema = 2: organisation replaces it`.
  - Two messages that no run reached are reworded: the one for a vault directory that
    changes during a write, and the one for a built-in tool file that does not load.
- **Not affected:**
  - `[legacy]`, and lines whose stamp has no id, such as `(by:claude 2026-11-02)`. The
    author's kind comes from `[legacy]`, else from the name's `[agents]` table, else it
    is `unknown` (row 72). Its id is still the `exograph-author/1` hash of contract 5.1,
    with the organisation as the principal.
  - `mixed` as a kind on records already written, on `[legacy]` names and on commits.
  - The index file format and its names: `catalog-v1.sqlite`,
    `shards/<repository id>-v1.sqlite`, `docs/contract/catalog-v1.sql`,
    `docs/contract/shard-v1.sql`, and `server.schema` in `status`, which is 1.
  - The write-log record version, `"v": 1`.
  - What the contract says of the shapes version 2 inherits: sections 0 to 6, wherever
    section 7 is silent.

## Converting a schema-1 root

There is no command for it. Stop every server of the root first.

1. **Move the vault** to `<root>/vaults/person/<principal>/`. The directory itself has
   to be there. A link put at that path was not indexed, and a write to it was refused.
2. **Rewrite `exograph.toml`:**
   - `schema = 2`.
   - `organisation = "<principal>"` in place of `principal`.
   - No `[vault]` table.
   - A `[people.<principal>]` table.
   - `owner = "person:<principal>"` in every `[agents.<name>]` table.
   - If the principal had an `[agents.<principal>]` table, remove it, since a name is a
     person or an agent and never both. Add `<principal> = "<its kind>"` under
     `[legacy]` (`ai` if the table gave no kind), unless `[legacy]` names it already.
   - Where an agent's kind was `mixed`, write `ai` or `human`, and add
     `<name> = "mixed"` under `[legacy]`, unless `[legacy]` names it already.
   - `[index]`, `[fetch]`, `[[repo]]`, the `model` and `harness` pins and what
     `[legacy]` held stay as they are.
3. **Run `exograph sync --root <root> --no-fetch`.** The index need not be deleted.
4. **Change how each client starts the server:**
   `--as agent:<name> --for person:<principal>` where it had `--agent <name>`, and
   `--as person:<principal>` where it had `--agent <principal>`.

The two `[legacy]` entries of step 2 keep the kind, and so the id, of stamps without an
id: a person's name has no `[agents]` table to take its kind from, and an agent can no
longer be `mixed`.

This recipe was run on 2026-12-12 on a root built for the purpose with a binary built
before the withdrawal: one repository, five notes, nine lines, a principal listed under
`[agents]`, an agent of kind `mixed`, a `[legacy]` table, a version 1 author record, and
three lines written through the server. The old binary's answers on that root were
compared line by line with the new binary's on the converted root, for 8 `read` calls
(7 at `detailed`) and 24 `search` calls by each of three callers: an agent for the
principal, the principal, and the `mixed` agent for the principal. The two "unless"
clauses of step 2 and the kind `ai` were run on a second root.

- **Kept:** every note path, line id, checksum and `loc.vault` (`person/<principal>`),
  every author's id and kind, the five authors without a record and the version 1
  record included, and every answer about the repository. Of the 96 answers, 3 are
  identical and 87 differ only by the two fields of the next point.
- **Different in those 87:** an answer that searched notes lists `vaults`, and an
  author without a record has no owner (`owners` is empty), as contract 7.5 says of a
  schema-2 root.
- **Different in the other 6,** two calls for each caller: `group_by: "path"` keys a
  note as `<vault>:<path>` (row 49), and the `author` filter's `principal` found 5 of
  the 9 lines it found before. It no longer finds the four lines of authors without a
  record other than the principal's own, since they have no owner to match.
- **`status`** lists four vaults in reach, not one: the person's, `org`, and the two
  agents' own, which the person reads and does not write. A write without a `vault`
  still goes to the person's.
- **New writes:** the agent acting for the principal, and the principal, each got the
  author id it had on the schema-1 root. The agent that was `mixed` got a new one,
  since its kind is hashed.
- **A session without a caller** read the vault before, and reads no note now (row 35).
- **A client left on `--agent <name>`** starts as the agent alone. It reached
  `agent/<name>` and `org`, found none of the converted notes, and wrote to
  `agent/<name>` under another author id. `--agent <principal>` did not start.
- **Deleting the index** before step 3 gave the same answers, but for the times and
  the remote head in `status`.

What cannot be kept:

- **The owner of an author without a record.** On a schema-1 root the principal owned
  every agent; on a schema-2 root such an author has no owner.
- **The ids of authors without a record, under another organisation name.** The
  organisation is hashed. With another name in the run, all five ids changed.
  Without the `[legacy]` entries of step 2, the principal's own and the `mixed`
  agent's changed.
- **A principal that is not a name** (a lowercase letter or digit, then letters, digits
  or `-`). It stays as the `organisation`, which keeps those ids, and the person takes
  a name that is one; `loc.vault` then names the new vault. This was run on a third
  root, where the two authors without a record kept their ids.
- **A vault outside the root.** Schema 1 took an absolute `[vault] path`. Schema 2 has
  no such key, and a link under `vaults/` is not a vault.

## Consequences

- **The frozen contract gains one paragraph and one row, and one sentence changed.**
  The preamble of `docs/CONTRACT.md` says what is withdrawn, that section 7 stands for
  a schema-2 root, and that sections 0 to 6 are read as the shapes version 2 inherits.
  Row 95 of table 7.8 replaces rows 27 and 34, the schema-1 half of row 30, and what
  the contract says elsewhere of a schema-1 root. Section 3.1 names `tools-v2.json` as
  the tool file. Every other line stays as written, the sentences about schema 1
  included: the paragraph and the row overrule them. No shape of version 2 changed,
  and contract version 2 stays frozen.
- **In `docs/contract/`,** `tools-v1.json` is deleted. The other three files are
  unchanged.
- **Two earlier notes are overtaken in one statement each,** and say so in a dated
  line. `2026-11-30-split-the-contract.md` lists `tools-v1.json` among the contract's
  files. `2026-12-05-contract-v2-frozen.md`, D8, says schema 1 keeps `mixed`; records,
  commits and answers that carry `mixed` are still read as they are.
- **The Exograph rows of the comparison of 2026-12-03**
  (`eval/compare/results/2026-12-03/`) were measured on a schema-1 root. They stay as
  committed. The tree of commit `cd019a2`, where this work started, builds a binary
  and an evaluation that run on one (`docs/landscape/hands-on.md`).
- **Not decided here:** whether the reading of version 1 author records should one day
  go as well. It would change the author of every line stamped with such an id, and
  needs its own note.
