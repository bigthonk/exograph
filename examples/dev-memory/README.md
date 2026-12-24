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
| `sources` | `title`, `quote` and perhaps `at` (`m4`). The words quoted must be there |
| `code` | `target` is `path`, `path#symbol` or `path#L10-L20`. `shows` is copied exactly from one line of it. `commit` is the indexed commit unless you give another whole id |
| `unsourced` | Where the person said it. Only for their own decision, rule or reason |
| `supersedes` | `note` and `line_id` of the line this replaces |
| `related` | Full URLs of GitHub issues, pull requests or commits. Kept as links, not opened |

It refuses an anchor that does not resolve or does not hold the passage, a quote the source
does not have, a claim with no evidence, a claim labeled `stated` that rests on code alone,
a claim made twice, a path both cited and listed as not cited, and a call outside the schema
of `note_append`. The server still has the last word. It drops a claim the vault already has,
and shows the nearest lines and those that cite the same code. Then it prints the preview and
the command that saves it:

```sh
python3 examples/dev-memory/save.py <code> <<< '<the same proposal>'
```

`save.py` checks the proposal again and writes over that same connection, to the memory at the
`root` of your opt-in. The code stands for the exact lines, the author and that one memory. If
the proposal, the note, the indexed commit or the memory at `root` is no longer what the
preview showed, it refuses. So a save does not land in another memory, even a copy, whatever
your client's own connection is set to. The author is the assistant acting for you.

It also holds on to that directory. A link switched during the save changes nothing, and if
another directory takes its place, the save stops. One gap is left: the few milliseconds in
which the server puts the note in place. Whoever can rename the memory, or a folder above it,
could swap it just then. `save.py` then says that it was replaced, not that it saved. For the
length of a save the memory has an empty `.save-...` folder. If one stays behind, delete it.

The server records as `evidence` what it showed the connection that writes, which here is only
what the check looked at. What the assistant read before is in the preview and is not saved.

A shared vault needs `--share team/<name>` each time. The preview says `SHARED`, and compares
only with lines of that vault. It names a file you read only if it is one of the project's.
The words of the claims themselves are for you to judge.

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
- `check.py` checks that a passage is in the code. Whether it supports the claim is for you
  to judge from the preview.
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

35 tests in about twenty seconds, on invented code and notes, against a real server. CI does not
run them.
