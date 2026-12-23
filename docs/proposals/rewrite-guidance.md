# Which guidance binds while the rewrite replaces the original

- Date: 2026-12-23, against revision `e6500a49e`
- For: the owner to decide (issue [#410](https://github.com/bigthonk/exograph/issues/410))
- Status: **proposed**. Nothing here is in effect until the owner accepts it. This file
  changes no governing instruction; section 6 lists the edits that would follow.

The repository holds three programs: the original in `src/`, the rewrite in Rattle's Rust
dialect (`rattle/rust/`) and the native Rattle rewrite (`rattle/rt/`). `KICKOFF.md`,
`docs/ARCHITECTURE.md` and parts of the contract were written when there was only the
first. This file sorts their directions into those that bind all three, those a recorded
decision has already replaced, and those only the owner can settle.

The rewrite is not released. The 0.1.0 archives, the Homebrew formula and the crate are
built from the original, and releases stay so until
[#351](https://github.com/bigthonk/exograph/issues/351).

## 1. Short answers for a new agent

| Question | Answer | Rests on |
|---|---|---|
| Is SQLite the store? | In the original only. Both rewrites keep their index as plain files under `index/rattle-v1/`. In all three the index is disposable; the truth is the files in the vaults and the git objects in the mirrors. | What the programs do (section 3). That the contract allows it: **decision 1** |
| Is there a UI? | Yes, the Brain Inspector stays. The original has it when built with the `ui` feature; release 0.1.0 came before it. The port to `rattle/rust/` is open work. | [#34's decision](../decisions/2026-12-21-embedded-ui.md), and the owner's in [#350](https://github.com/bigthonk/exograph/issues/350) |
| May I add a feature to `src/`? | No. It takes only fixes that the comparison with the rewrite needs. | [The freeze](../decisions/2026-12-23-freeze-the-original.md), rule 2 |
| Where does new behaviour go? | `rattle/rust/`, with the native twin in `rattle/rt/` where one exists. | The freeze, rule 2, and [RATTLE.md](../RATTLE.md) |
| Where does #329 go? | Into the rewrite. Not into `src/`. | The freeze, applied in section 5: **decision 2** |
| May I edit the contract? | Not without a decision note. That covers `docs/CONTRACT.md` and `docs/contract/`. | [Contract version 2 is frozen](../decisions/2026-12-05-contract-v2-frozen.md) |
| Does Exograph commit my notes? | Not in local mode. A hosted server does, on a timer, unless Rattle built it (section 3). | [Contract 7.7](../CONTRACT.md#77-git-in-vaults) |

The order already written down is: `KICKOFF.md` governs, then the contract, then
`docs/ARCHITECTURE.md`. A change to a rule or to the contract goes in a note under
`docs/decisions/` ([CONTRIBUTING](../../CONTRIBUTING.md)), so the owner's later decision
holds over the older text it contradicts. Where no decision covers a conflict, ask; do not
pick the reading that suits the task.

## 2. Which directions still bind

**Binds**: follow it in all three programs. **Replaced**: a recorded decision already
changed it. **Original only**: true of `src/`, and proposed not to bind the rewrites.
**Unclear** and **In conflict** wait for the decision named beside them. The tables say
what a program must do, not that each one already does it.

### KICKOFF.md

| Direction | Now | Why |
|---|---|---|
| Truth is in git; everything else is an index that can be deleted and rebuilt | Binds | Contract 0, rules 1 to 3 |
| "a Markdown vault" for one data owner | Replaced | [One vault per scope](../decisions/2026-12-03-scopes-identity-agents.md) |
| "one SQLite file per repository plus a catalog"; Store: SQLite with FTS5; text index: FTS5 trigram | Original only | Decision 1 |
| Language: Rust, one static binary | Binds for what is released | #347 makes the Cargo-built rewrite the product. The native program is Rattle and is not for release |
| Parsing with tree-sitter, Git through `gix`, MCP through `rmcp` | Original only | [The rewrite's rules](../../rattle/CONVENTIONS.md) allow std only, except in `rattle/rust/platform/`. Decision 3 |
| System `git` subprocess for fetch and ls-remote | In conflict | The same conflict as in the contract, below. Decision 1 |
| No model in the indexing path; eight tools; locations, never summaries; authorship on every line | Binds | Contract 0, 3 and 5 |
| Naming: `exograph`, never `exo`; agents never publish | Binds | The rewrite's `exograph` crate keeps `publish = false` |
| Rule 1, no new features, tools, modules or dependencies without asking | Binds | |
| Rule 1, the cap of ten modules | Unclear | It counts the modules of `src/`. The rewrites have 36 and 37 crates, and no note says how the cap applies. Decision 3 |
| Rule 2, no feature without a failing evaluation question | Binds for new features | Unclear for work that only matches the original, such as the UI port. CONTRIBUTING asks a fix for a failing test instead. Decision 6 |
| Rule 6, do not push | Replaced in part | [Branches may be pushed](../decisions/2026-11-30-commit-and-push.md). Pushing `main` or tags, force pushes, rewriting history, creating remotes, deleting remote branches and merging still need asking |
| Rules 4, 5, 7, 8 and 9 (licences, public data, honest numbers, tests, invented rules) | Binds | |
| Not doing: "Human UI" | Replaced | The owner decided on a UI in #34 and to keep it in #350. Neither names this line, so it still reads as a ban |
| Not doing: dashboards, review queues | Replaced in part | The Inspector's [review](../decisions/2026-12-21-api-triage-routes.md) and [activity](../decisions/2026-12-21-api-activity.md) views only |
| Not doing: embeddings, a graph database, extracted summaries, agent-written SQL, language servers, a Writers page, anything else of the previous system | Binds | |
| Rule 3, stop at review gates, and the session plan that sets them | Unclear | Work now runs from issues. The last stage, "Scale and hybrid", is not finished: embeddings are not built. Decision 4 |

### docs/ARCHITECTURE.md

It describes the original, and says so only by naming `src/`. Do not read its index, locks
or module map as a design for the rewrites. Theirs are in the `NOTES.md` of each crate.
Where it restates the contract (reach, the line grammar, the write log), follow the
contract. Whether hosted commits bind the rewrites waits for decision 1, and the web UI is
not planned for the native program.

It was not checked line by line here. For the original itself, at least these places are
out of date:

- The root layout leaves out `index/events-v1.sqlite`.
- "Local and hosted" says the HTTP server refuses any `Origin`. With `--ui`, the pages and
  `/api/*` accept the server's own (contract 7.8, row 98).
- The module map gives four commands and omits `init`, `ui` and `demo`.
- "What is not built" lists a user interface, which the file describes under "The web UI".

### Contract, sections 0 to 2

| Part | Now | Note |
|---|---|---|
| 0, the six rules, and the encodings used in tool calls and vault text | Binds | |
| 0, the SQL column of the encodings | Original only | The rewrites have no SQL. Decision 1 |
| 0, "the binary and the tests load the three files as they are" | Binds for `tools-v2.json` | The two `.sql` files: original only. Decision 1 |
| 1, truth, `mirrors/`, `.lock`, file modes, `index/` always safe to delete | Binds | |
| 1, one `vault/`, and a config with `schema = 1`, `principal` and `[vault]` | Replaced | 7.1 and 7.2: `vaults/` and `schema = 2`. [No command starts](../decisions/2026-12-11-schema-1-withdrawn.md) on the config shown there |
| 1, one server process per client, and the agent name fixed when the server starts | Replaced in part | 7.4: true over stdio. A hosted server serves many clients and takes the caller from each credential |
| 1, "It never runs git here", of the vault | Replaced | 7.7: `git init` for a new vault, and commits in hosted mode |
| 7.7 and 7.8, rows 25, 46 and 77: the server runs `git init` and commits hosted vaults | In conflict | Both rewrites write a new vault's empty repository as files. The Rattle builds of both cannot start git, so they never commit. Decision 1 |
| 1, the file names inside `index/` | Original only | Decision 1 |
| 1, "exograph only reads" `exograph.toml` | Binds | `init` may write a new one and never replaces one (7.8, row 96). #329 runs into this; see section 5 |
| 7.8, row 85, what a mirror holds: branches, tags, notes and any ref tracked by its full name, and no other, such as an untracked `refs/pull/*` | Binds | |
| 1 and 7.8, row 85, that mirrors change "only by running system git" | In conflict | The rewrite fetches in process. Its Cargo build is to use system git for more sources ([#348](https://github.com/bigthonk/exograph/issues/348)). Decision 1 |
| 2, the tables, their SQL and the SQLite version | Original only | Decision 1 |
| 2.1, the resolvers and tiers | Binds | Tool answers carry them |

## 3. The two storage layouts

There are three programs but two layouts: the native rewrite writes the same
`index/rattle-v1/` as the dialect one, and its tests compare the two byte for byte, times
and root paths aside. Both layouts sit in one root and leave each other alone. Paths are
relative to the root; `<repo>` is a repository id.

| What | Original | Both rewrites |
|---|---|---|
| Indexer lease | `index/lease.lock` | `index/rattle-v1/sync.lock` |
| Notes index | `index/catalog-v1.sqlite` | `index/rattle-v1/vault/index`, `vault/stamp` |
| Repository index | `index/shards/<repo>-v1.sqlite` | `index/rattle-v1/repos/<repo>/`: `state`, `blobs`, `facts/`, and `refs/<hash of the ref name>/` with `graph-`, `history-` and `text-<commit>` |
| What the remote was last seen at | Columns in the catalog | `index/rattle-v1/repos/<repo>/remote` |
| Live activity | `index/events-v1.sqlite` | None yet |
| Config, notes, mirrors, credentials, write lock | `exograph.toml`, `vaults/`, `mirrors/<repo>.git`, `credentials/`, `.lock` | The same files |

The write lock is shared, so writers of different programs take turns. The lease is not:
an original and a rewrite serving one root both index it, and both fetch into the same
mirrors.

### Durable: keep and back up

- `exograph.toml`.
- All of `vaults/`: notes, `sources/`, each vault's `.git`, and `.exograph/authors/` and
  `.exograph/writes/`, which say who wrote each line and what they had been shown.
- `mirrors/`. They can be fetched again only while the remote still exists and still
  holds the commits that notes point at.
- `credentials/`, on a hosted root. Neither truth nor index: it holds token hashes and
  revocations. Nothing rebuilds it, and it is kept apart from the notes' backup.

[The restore drill](../../eval/restore/README.md) has the steps, written for the original.

### Disposable: safe to delete

- Everything under `index/`, in either layout. `exograph sync` builds it again, apart from
  live events.
- `.lock` holds no data. Leave it alone while anything is running.

### Optional live events

Live history is a convenience, never evidence. Deleting it loses recent activity and
nothing else, and no tool reads it. [Its decision](../decisions/2026-12-21-live-activity-events.md)
binds any port: the file stays under `index/`, is bounded (1,000 events a session, 5,000
in all, 24 hours), holds no note text, and never slows a call. Each viewer gets only the
events its chain and vaults allow, checked again while a stream runs.

The file itself is another matter. The contract (section 1, and 7.8 row 100) and that
decision name `index/events-v1.sqlite`, so the rewrite may use another name and format
only if decision 1 is accepted. [#446](https://github.com/bigthonk/exograph/pull/446) proposes one, and
[#363](https://github.com/bigthonk/exograph/issues/363) asks that it be settled with the
port's integration owner. This file does not choose it.

### The local commit rule

- **Local mode never commits a vault.** That covers `serve` over stdio, `call` and
  `exograph ui`. A new vault gets an empty git repository, and its history is the
  person's to make.
- So a fresh note is an untracked file. Cloning or pushing a vault does not back it up.
  Copy the files, hidden ones included.
- **A hosted server commits.** Its first commit takes in every vault that has a `.git`,
  with whatever is uncommitted there, such as notes written earlier in local mode. After
  that it commits the vaults written since, every `[hosted] commit_seconds` and when it
  stops. The original and the Cargo build of `rattle/rust/` do this. The Rattle
  builds cannot start git, so they leave hosted vaults uncommitted.
- This is about users' vaults. The rule on commits to this repository is KICKOFF rule 6,
  as changed in section 2.

## 4. Original and replacement paths in this repository

The last column is the layout [#352](https://github.com/bigthonk/exograph/issues/352)
asks for once the original is removed. It does not exist yet: use the middle columns.

| Part | Original (frozen) | Rewrite | Native twin | After #352 |
|---|---|---|---|---|
| Program and command line | `src/main.rs`, `src/mcp/clients.rs` | `rattle/rust/crates/exograph/`, `rattle/rust/crates/exo_cli/` | `rattle/rt/crates/exograph/`, `rattle/rt/crates/exo_cli/` | `crates/`, `rattle/crates/` |
| Config and `init` | `src/store/config.rs`, `src/store/init.rs` | `rattle/rust/crates/exo_config/` | `rattle/rt/crates/exo_config/` | same pattern |
| Index, `sync`, indexer | `src/store/`, `src/mcp/server.rs` | `rattle/rust/crates/exo_tools/` | `rattle/rt/crates/exo_tools/` | same pattern |
| The eight tools | `src/mcp/tools/` | `rattle/rust/crates/exo_tools/` | `rattle/rt/crates/exo_tools/` | same pattern |
| MCP and HTTP | `src/mcp/` | `rattle/rust/crates/exo_mcp/`, `rattle/rust/crates/exo_http/` | `rattle/rt/crates/exo_mcp/`, `rattle/rt/crates/exo_http/` | same pattern |
| `exograph demo` | `src/demo.rs` | Open: [#469](https://github.com/bigthonk/exograph/issues/469) | None | |
| Identities, reach, credentials | `src/access/` | `rattle/rust/crates/exo_access/` | `rattle/rt/crates/exo_access/` | same pattern |
| Mirrors: reading | `src/git/` | `rattle/rust/crates/exo_git/` | `rattle/rt/crates/exo_git/` | same pattern |
| Mirrors: clone and fetch | `src/git/mirror.rs` | `rattle/rust/crates/exo_fetch/`, `rattle/rust/crates/exo_smart/` | the same names under `rattle/rt/crates/` | same pattern |
| History, diffs, blame | `src/history/` | `rattle/rust/crates/exo_history/`, `rattle/rust/crates/exo_diff/` | the same names | same pattern |
| Symbols and the code graph | `src/syntax/` | `rattle/rust/crates/exo_syntax/`, `rattle/rust/crates/exo_graph/`, `rattle/rust/crates/exo_code/` | the same names | same pattern |
| Text search | `src/text/` | `rattle/rust/crates/exo_text/`, `rattle/rust/crates/exo_search/`, `rattle/rust/crates/exo_regex/` | the same names | same pattern |
| Notes: parse, index, write | `src/vault/` | `rattle/rust/crates/exo_vault/`, `rattle/rust/crates/exo_notes/`, `rattle/rust/crates/exo_write/` | the same names under `rattle/rt/crates/` | same pattern |
| Starting programs, signals | in the modules above | `rattle/rust/platform/` | None: Rattle cannot start a process | not named by #352 |
| UI server | `src/mcp/api/`, `src/mcp/events/` | Open: #350 | None planned in #350 | |
| UI pages | `ui/` | the same `ui/` | | `ui/` |
| What the original does | `tests/` | `fixtures/compat/`, played through `rattle/rust/compat/` | compared with the rewrite | `fixtures/`, `tests/` |

In `rattle/rust/`, `cargo test --locked -p exo_cli -p exograph --test reference` compares
the rewrite with those fixtures.

The freeze note names `src/` only, while #347 names `src/` and `tests/`. Decision 5
settles what that means for `tests/`.

## 5. How #329 fits the #347 freeze

[#329](https://github.com/bigthonk/exograph/issues/329) asks that one command add a
repository, that running servers pick it up, and that `sync` not dead-end while a server
holds the lease. It was filed against the original, and
[#339](https://github.com/bigthonk/exograph/pull/339), still open, builds the second part
in `src/`. #339 was opened on 2026-12-23 at 01:21 UTC, before the tag `legacy-rust-final`
was made at 02:29.

**It is new behaviour, so the freeze sends it to the rewrite.** The comparison does not
need it: the original and the rewrite fail in the same way today. With a debug build of
each at `e6500a49e`, on a scratch root with a server running:

| | Original | Rewrite |
|---|---|---|
| A symbol from a `[[repo]]` added 10 seconds earlier, with `poll_seconds = 1` | Not found | Not found |
| The same search after restarting the server | Found | Found |
| `exograph sync` while the server runs | Refused, exit 1 | Refused, exit 1 |
| `exograph repo add` | Unknown command | Unknown command |

**Proposed resolution (decision 2):**

1. #329 stays open. As a new feature it first needs its failing evaluation question; the
   acceptance scenario in the issue, several servers and one command, is the one to write.
2. It is built in `rattle/rust/`: the command in `exo_cli` and `exo_config`, following the
   config and answering `sync` in `exo_tools`. The native twins change with it, because
   their tests compare answers and usage text.
3. #339 is not merged into `src/`. Its decision note and tests are the best description of
   the wanted behaviour, such as what a half-written file or a changed URL does. They
   carry over; its handling of SQLite files does not.
4. Two parts change the contract, so each needs a decision note and a row in 7.8 first:
   a command that **writes** `exograph.toml`, and any new field in `status`, such as
   #339's `server.config_error`. An MCP tool for adding repositories stays out, as #329
   itself says.
5. The change is a deliberate difference from the original: numbered in the crate's
   `NOTES.md`, listed in `fixtures/compat/differences.json`, and marked in each fixture
   that shows it. The tag does not move and nothing is recorded again.
6. It does not hold up #352, which lists #329 only in case it lands in the original. Once
   this resolution is accepted and steps 1 and 4 are done, following the config depends
   on nothing else. Tracking a local path or an ssh URL also needs #348.

**What it costs.** People on a release built from the original keep
[today's steps](../GUIDE.md#set-up-for-one-person): edit `exograph.toml`, then restart each
client's server. They get the command once a release is built from a rewrite that has it.

**The alternative** is an exception by the owner: merge #339 into `src/`, tag
`legacy-rust-final-2`, and record the fixtures again, as rule 2 of the freeze requires.
The new tag would take in `exograph demo` too, so the fixtures would show that gap as well.
Users get part of #329 sooner, but the rewrite still needs all of it before #352, so the
work is done twice. `exograph demo` shows this: it reached `src/` after the tag, and the
rewrite now owes it ([#469](https://github.com/bigthonk/exograph/issues/469)). The freeze
note records that as a debt, not as leave for the next feature.

## 6. What the owner is asked to decide

| # | Decision | Recommended | If accepted, edit |
|---|---|---|---|
| 1 | Do these bind the rewrites: the SQL of contract 0 and 2, with the two `.sql` files (the resolvers and tiers of 2.1 do bind); the file names inside `index/`, live events included; and which steps must run system git (fetching, `git init`, hosted commits)? | No, on these terms. Each of the two layouts keeps its own index under `index/`, held to the rest of contract 0 and to "always safe to delete". Mirrors hold what row 85 says, however they are fetched. A new vault is a valid empty git repository, however it is made. A build that cannot commit hosted vaults says so in its docs and is not the released one. | A new decision note, a row in contract 7.8 that names sections 0 to 2 and rows 25, 46, 50, 77, 85 and 100, and KICKOFF's index bullet and its store, text index and Git rows |
| 2 | Is #329 built in the rewrite only? | Yes, as in section 5. | #329 and #339, by comment. The contract parts get notes of their own |
| 3 | Do KICKOFF's module cap and library choices apply to the rewrites? | The library choices do not. In place of the cap, a new crate needs asking. The dependency rules of `rattle/CONVENTIONS.md` stand: std only, with `rattle/rust/platform/` the one place for an outside crate, and that needs asking too. | KICKOFF rule 1 and its decision table |
| 4 | Is KICKOFF's session plan, with the gates of rule 3, still how work is run? | No: close it as a dated record, and move its unfinished stage to issues. Changes to the contract, releases and merges still wait for the owner. | KICKOFF rule 3, a dated line above the plan, and the "stage 5" of its embeddings line |
| 5 | Does the freeze cover `tests/`? | Yes for new behaviour of the original. Tests may still change to run against the rewrite, or to cover files outside `src/`. | A dated line in the freeze note |
| 6 | Does work that only matches the original need a failing evaluation question? | No: a failing compatibility fixture or test is enough. | KICKOFF rule 2, by a dated line |

Some plain corrections are due whatever is decided, and also wait for approval:

- KICKOFF's "Human UI" line should point to #34's decision.
- `docs/ARCHITECTURE.md` should say at the top that it describes the original, with the
  places listed in section 2 corrected.
- `CONTRIBUTING.md` still calls the contract a draft. It is frozen.
- The contract's opening says the hosted commits of 7.7 are not implemented. They are, in
  the original and the Cargo build of the rewrite. Like any contract edit, this one needs
  a decision note, decision 1's or its own.

**Records stay as they were written.** Decision notes, audits and `docs/archive/` keep
their dates and text. A note that is overtaken gets one dated line pointing to the newer
one, as [the freeze of version 2](../decisions/2026-12-05-contract-v2-frozen.md) has.

## 7. What was checked

On Linux x86-64, on 2026-12-23, with debug builds of `src/` and `rattle/rust/` at
`e6500a49e` and invented data:

- Both programs indexed one root. The files were those of section 3, and neither
  changed a byte in `vaults/`.
- After `rm -rf index/` and a sync, each program gave the same four answers as before
  (two searches, a read and a map), and the two programs agreed with each other.
- A note written in local mode, its author record and its log were untracked, and the
  vault had no commits.
- With both programs serving one root, each said it was the indexer.
- The table in section 5.

Not run: the native program, whose layout and limits here come from its sources and
`NOTES.md`; hosted commits; and anything on macOS. The shared write lock was read in the
sources, not raced.
