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

The assistant gives this to `check.py` on standard input. The check never writes. In a
proposal an apostrophe is `\u0027`, so that the shell's quotes hold:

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
code stands for the proposal, the exact lines, the versions of the sources, the author and that
one memory. If any of these is no longer what the preview showed, or the note or the indexed
commit of the code cited has changed, it refuses, and you need a new preview. So a save does not land in another
memory, even a copy, whatever your client's own connection is set to. The author is the assistant
acting for you. A save sent twice adds nothing the second time and says where the lines are.

It also holds on to that directory. A link switched during the save changes nothing, and if
another directory takes its place, the save stops. One gap is left: the few milliseconds in
which the server puts the note in place. Whoever can rename the memory, or a folder above it,
could swap it just then. `save.py` then says that it was replaced, not that it saved. For the
length of a save the memory has an empty `.save-...` folder. If one stays behind, delete it.

**What is kept.** The preview prints each line as it will stand in the note. The passages you see
beside it are there for you to judge, and are not kept. The server also records what it showed the
connection that writes. `save.py` opens one for that alone, and has it shown the cited sources and
nothing else, so what stays is the version of each. The server compares only the note with what
the preview saw. A source edited in the milliseconds between its last look and the write does not stop
the save, but the version kept is the one you approved, and reading back shows that it changed.
What the search for older lines turned up is
not in it, and neither is what the assistant read before: no record of that is made up. The
preview lists what was read and not cited, and says what a later reader will miss.

A shared vault needs `--share team/<name>` each time. The preview says `SHARED`, and compares
only with lines of that vault. It names a file you read only if it is one of the project's.
The words of the claims themselves are for you to judge.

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
| `shown` | The session that saved the line was shown this too. The line does not cite it, so it is no support |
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

57 tests in about thirty seconds, on invented code and notes, against a real server. CI does not
run them.
