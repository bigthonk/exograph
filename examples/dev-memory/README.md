# Use Exograph while you build Exograph

An indexed repository and a full vault can sit side by side with nothing between them. This
folder makes the connection part of ordinary work: an assistant offers what a task settled,
with the code that shows it, and you tie older notes to code one link at a time.

[AGENTS.md](../../AGENTS.md) tells the assistant when to look and when to offer. The
commands here check the claims, so that a wrong anchor is refused and not just discouraged.
How it went on a real question is in [eval/dev_memory](../../eval/dev_memory/README.md).

## Opt in

Nothing happens until you do. You need Python 3.9 or later, a source build and
[a memory](../../docs/GUIDE.md#set-up-for-one-person) that indexes this repository:

```sh
exograph repo add https://github.com/bigthonk/exograph.git
```

Then put `.exograph-dev.json` at the top of your checkout. Git ignores it, because it names
a private folder:

```json
{"project": "github.com/bigthonk/exograph", "root": "/path/to/your/memory",
 "person": "person:alice", "agent": "agent:claude-code", "capture": "ask"}
```

| Key | Means |
|---|---|
| `capture` | `ask` lets an assistant offer a save. `off`, or no key, stops the check. There is no setting that saves unasked |
| `vault` | Where saves and link reviews go. Your private vault unless you name another |
| `binary` | The `exograph` to run, if it is not on `PATH` |

Register the server with your client under the same root and names
([Claude Code](../memory-workflow/clients/claude-code.md),
[Codex](../memory-workflow/clients/codex.md), [Cursor](../memory-workflow/clients/cursor.md)).
Keep the client's approval prompt for `save.py` and for `note_append`. The repository's Claude
Code settings always ask for both. To stop, delete the file.

## A proposal

The assistant gives this to `check.py` on standard input. Checking never writes to any vault or
note (while checking or saving, an empty `.save-...` folder holds the open directory handle and
is removed when the command finishes); `--bind` writes only a local proposal file outside the
checkout and memory, and `--compare` is read-only on vaults. In a proposal an apostrophe is `\u0027`, so that the shell's quotes hold:

```sh
python3 examples/dev-memory/check.py <<< '{"note": "decisions/line-ids.md", "title": "Line ids",
 "claims": [
  {"category": "finding", "provenance": "inferred",
   "text": "Two identical lines in one note share an id",
   "code": [{"target": "docs/CONTRACT.md", "shows": "Identical lines in one note share an id"}],
   "related": ["https://github.com/bigthonk/exograph/issues/566"]}],
 "read_not_cited": ["docs/GUIDE.md"]}'
```

| Field of a claim | |
|---|---|
| `category`, `text`, `provenance`, `date` | As `note_append` takes them. `text` is one plain sentence |
| `because` | The reason a person gave for their `decision` or `rule`, kept in the same line. With a source, it must be there word for word |
| `sources` | `title`, `quote` and perhaps `at` (`m4`). The words quoted must be there. A source of another vault cannot be cited |
| `code` | `target` is `path`, `path#symbol` or `path#L10-L20`. `shows` is copied exactly from one line of it. `commit` is the indexed commit unless you give another whole id |
| `unsourced` | Where the person said it. Only for their own decision, rule or reason |
| `supersedes` | `note` and `line_id` of the line this replaces |
| `related` | Full URLs of GitHub issues, pull requests or commits. Kept as links, not opened |

Whose word a claim is follows from its label and category, and the preview says it:

| Preview says | Claim |
|---|---|
| a person's decision, rule or reason | `stated`, with a source or `unsourced` |
| an automated result | `result`, `stated`: what a program printed. Save its output under `sources/` first, and cite that |
| what a source says | Any other `stated` claim |
| an agent's inference | `inferred` or `hunch`, whatever the category |

Only a person's word replaces a person's word. A finding or a result that speaks against a
decision is saved beside it, for the person to answer.

It refuses an anchor that does not resolve or does not hold the passage, a quote the source
does not have, a claim with no evidence, a claim labeled `stated` that rests on code alone,
a claim made twice, a path both cited and listed as not cited, and a call outside the schema
of `note_append`. The server still has the last word. It drops a claim the vault already has. The
same words as another kind of line, or with another reason, source or day, are refused until you
replace the older line, so that nothing is dropped unseen. It shows the nearest lines and those
that cite the same code. Then it prints the preview and
the command that saves it:

```sh
python3 examples/dev-memory/save.py <code> <<< '<the same proposal>'
```

`save.py` checks the proposal again and writes to the memory at the `root` of your opt-in. The
code stands for the proposal, the exact lines, all supporting revisions reviewed (cited sources
and how their titles resolve, cited code targets and the repository's indexed commit when code is
cited, superseded notes and standing target lines, and the destination note), the author and that
one memory. Immediately before `note_append`, `save.py` re-reads those supporting revisions under
the saving identity. If any of them is no longer what the preview showed or can no longer be read,
it refuses without writing, and you need a new preview. The save uses your opt-in independently
of your client's connection. The author is the assistant acting for you.

A retry adds nothing if the approved lines already stand in the destination. The command checks
the author and exact text, including anchors and related links. For stdin retries it reconstructs
the approved write and checks the code again, including the quotes and passages omitted from
the note. For a replacement within the same note, removing just the approved lines must restore
the reviewed checksum. If the original write cannot be established (for example, if an earlier
preview skipped duplicates or the file has mixed line endings), get a new preview.

It also holds on to that directory. A link switched during the save changes nothing, and if
another directory takes its place before the pre-append identity check (or without the temporary
`.save-...` marker), the save stops. Because the server opens files by pathname and has no
client-supplied root-inode precondition, a local actor with write permission on the parent
directory who copies the live memory (including `.save-...`), swaps the copy into place after
the pre-append identity check (including while waiting on `.lock`), and restores the original
before `note_append` returns can still race the write; if the directory is still replaced when
`note_append` returns, `save.py` reports that it was replaced rather than claiming it saved. For
the length of a check or save the memory has an empty `.save-...` folder. If one stays behind,
delete it.

**What is kept.** The preview prints each line as it will stand in the note. The passages you see
beside it are there for you to judge, and are not kept. The server also records what it showed the
connection that writes. `save.py` opens one for that alone, and has it shown the cited sources and
nothing else, so what stays is the version of each. Non-source pre-append re-reads (code and
superseded notes) run on a separate read-only session under the same saving identity so they do
not add uncited entries to the write connection's evidence log.
What the search for older lines turned up is
not in it, and neither is what the assistant read before: no record of that is made up. The
preview lists what was read and not cited, and says what a later reader will miss.

A shared vault needs `--share team/<name>` each time. The preview says `SHARED`, and compares
only with lines of that vault. It names a file you read only if it is one of the project's.
The words of the claims themselves are for you to judge.

## Bound proposals and stale rationales

When investigation and saving happen in separate sessions, a citation can still resolve after its
meaning changes between them (for example, a later message added to a source note, a second note
giving a source title an ambiguous match, a new commit advancing the repository while an older
explicit `commit` anchor still resolves, or a line added to a superseded note while the replaced
line id stays standing).

To keep the exact reviewed revisions and preserve an unsaved proposal for comparison if saving is
refused, bind the preview to a private file outside both the git checkout and the memory root:

```sh
python3 examples/dev-memory/check.py --bind /path/to/pending.json <<< '{...}'
python3 examples/dev-memory/save.py <code> --bound /path/to/pending.json
```

For a shared vault, pass `--share team/<name>` to every command. Both `check.py --bind` and
`save.py --keep-unsaved` write atomically with mode `0600` using descriptor-relative operations
on a parent directory whose ancestors are checked before creation and again before placement, fail
closed if ancestry cannot be verified, and refuse symlinks and paths inside any memory root,
vault, or git repository (including bare git repositories). `--keep-unsaved` requires a new
file. `--bind` can replace an existing file only if it validates as a bound or kept proposal.
Use a directory you control. Another process could still move the directory or swap the file
between the last check and placement. Note the difference between
what the server keeps and what the local proposal file keeps: the memory and write log never keep
quotes, passages, or `read_not_cited`, whereas a local `--bind` or `--keep-unsaved` JSON file
retains the full proposal (including quotes, passages, and `read_not_cited`) so you can compare
or re-check it. Treat that file as private.

If you use the stdin workflow instead of `--bind`, pass `--keep-unsaved /path/to/unsaved.json` to
`save.py`: if saving is refused before append, the unsaved proposal and refusal reason are saved
there for inspection.

When `save.py --bound` refuses because a premise changed or cannot be read, it writes nothing,
leaves the bound proposal file intact on disk, and reports each issue under one of two labels:

| Label | Means |
|---|---|
| `mismatch` | Negative result: the saving identity read the supporting item and verified that it differs from the reviewed revision (changed checksum, title became ambiguous or resolved to another path, indexed commit or code target changed, superseded note changed or line is gone/already superseded, or destination note changed) |
| `missing` | Missing data: the saving identity could not verify the supporting item because it is absent, oversize, unindexed, shortened (`cut`), or outside this identity's access boundary |

Access boundaries are preserved: vault write permission is checked before probing any notes, and
absent notes are never distinguished from inaccessible ones.

To inspect an unsaved bound proposal against the current memory without writing anything (works
even with `capture` off):

```sh
python3 examples/dev-memory/check.py --compare /path/to/pending.json
```

To generate a fresh preview and new approval code from an unsaved or bound proposal file:

```sh
python3 examples/dev-memory/check.py --from /path/to/pending.json --bind /path/to/pending-v2.json
```

**Remaining races and limitations (no transactional protection).** Exograph's `note_append` tool
enforces `expected_checksum` only on the destination note (or create-only for a new note); it has
no cross-file transaction or multi-note precondition. Re-reading immediately before `note_append`
narrows the staleness window but does not close it completely:

- **Per-item last-read-to-append gap**: pre-append re-reads run sequentially (code and superseded
  notes on a read-only verification session, then cited sources and a final indexed-head check on
  the write connection, then `note_append`). For each supporting item, a change that lands after
  that item's own last read and before `note_append` takes the vault write lock—including changes
  while subsequent verification calls are still running—is not prevented and `note_append` still
  lands. For a source, the write log records the approved version the write session was shown and
  `recall.py` shows that the source changed. For a superseded line in another note, `save.py`
  reports any `unresolved` replacement from `note_append`, and both replacements may stand if
  another note superseded the target in that gap. For code, the anchor stays pinned to its commit
  and drift is shown on read-back and in `links.py tally`.
- **Destination note race**: guarded by the server's `expected_checksum` / create-only check under
  the vault write lock; a concurrent edit returns `stale_checksum` and appends nothing.
- **Access change in the final gap**: the server re-reads `exograph.toml` per call, so access
  removed before `note_append` is refused by the server with no write; access removed after
  `note_append` does not undo an already-landed append.
- **Root directory copy/swap race**: because `exograph` opens files by pathname without a
  client-supplied root-inode precondition, `save.py`'s `.save-...` pinning and pre/post `same_dir`
  inode checks cannot stop a local actor with parent-directory write permission from copying the
  live memory (including `.save-...`), swapping it into place after the pre-append identity check
  (including while waiting on `.lock`), and restoring the original before `note_append` returns.
- **Output-directory rename race**: `check.py --bind` and `save.py --keep-unsaved` hold the output
  parent directory descriptor and re-check its ancestry before placement, but cannot lock the
  filesystem against a concurrent local process moving that external directory into a vault
  between the check and placement.
- **Scope**: revision binding detects byte-level changes to cited sources, superseded notes, cited
  code/head, and the destination note, as well as title ambiguity and cross-note supersession. It
  does not track uncited notes (`read_not_cited`) or decide whether prose still follows logically.

## Read it back

A later session, or another person's assistant, needs only the memory:

```sh
python3 examples/dev-memory/recall.py decisions/overview.md --vault team/map
```

It reads as the person and agent of the opt-in, never writes, and works with capture off. For
each line of the note it shows whose word it is, the reason, the source with its words, the code
as it was pinned, and who saved it. What holds only from a later day comes next, and then what no
longer holds, with all it rested on and the line that replaced it.

| Row | Means |
|---|---|
| `source` | The source cited, and its version today. A line names no version of its own: what is known is which one the session that saved it was shown |
| `says` | The words at the place cited, in the version that session was shown |
| `says now` | The words there today. That session was shown another version, or none: see `missing` |
| `shown` | The session that saved the line was shown this too. If the line does not cite it, it is no support |
| `missing` | What is not recorded or cannot be opened, such as the reason or the version of a source |

A line written by hand, or by another client, has less to show, and `missing` says so. A label
is the word of whoever saved the line. A recorded decision approves nothing and permits no
deployment.

[handoff.md](handoff.md) is a whole run: a source that may not travel, two refused saves, the
save, the same save again, and another person's assistant that reads the note before and after a
correction. Run it yourself, with no model and no network:

```sh
cargo build --release --locked --manifest-path rattle/rust/Cargo.toml -p exograph
python3 examples/dev-memory/handoff.py
```

It works in a temporary memory and fails when a run differs from that file. After a wanted
change of wording, save its output there.

## Older notes

```sh
python3 examples/dev-memory/links.py list      # shows suggestions, writes nothing
python3 examples/dev-memory/links.py review    # you answer each one, at a terminal
python3 examples/dev-memory/links.py tally
```

A line with no anchor gets a suggestion when it names a file, a symbol, a component (a
directory with an entry file) or a heading under `docs/`, and only one place matches. The
last two are loose, so they are left out in a note that already has an anchor. You
see the target, the full commit, the passage and the reason for the match. If several
places match, it stays unresolved and lists them.

- `accept` links the line to that code. `correct` takes another place, shows it, and asks
  again. `reject` remembers that this is not the code. Enter leaves it for next time.
- Each answer is a line of yours, with the day, in `reviews/code-links.md` of the same
  vault. It points at the older line, which is never changed.
- A rejected place is not suggested again for that line. A name you linked is settled. If somebody else answered it meanwhile, nothing
  is added.
- A match is with today's code. It says nothing about what the author of the note had read.

`tally` counts what the memory can show: anchors, links, decisions with neither, accepted,
corrected and rejected suggestions, drift, and lines said twice. It cannot count prompts
you dismissed or found annoying, because those are not kept.

## What rests on whom

- The server stamps the author, refuses a changed note, and keeps you out of vaults you
  may not reach. A vault you cannot reach reads the same as one that does not exist.
- `check.py` checks that a passage is in the code, and a reason in its source. Whether they
  support the claim is for you to judge from the preview.
- That the assistant waits for your "save" rests on AGENTS.md and the client's approval
  prompt. `save.py` cannot see who said it.
- The match is on names, not on meaning. "The map redraws" suggests nothing if no file,
  directory or heading is called that.
- Edit an older line by hand and its id changes, so it is suggested again.

## Checks

```sh
cargo build --release --locked --manifest-path rattle/rust/Cargo.toml -p exograph
python3 examples/dev-memory/test_dev_memory.py
```

The tests use invented code and notes against a real server. CI runs them in the
[examples and evaluations job](../../scripts/example-tests/README.md#in-ci) on
every push to `main` and on pull requests that take the full route.
