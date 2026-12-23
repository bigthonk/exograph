# Show teammates exactly what will be shared

Design work for issue 421: can I move a decision from my private notes into the team
safely? Nothing here is built into the product, and no tool, route or policy changes.

| File | Holds |
|---|---|
| [`PROPOSAL.md`](PROPOSAL.md) | The proposed share, what cannot be recalled, what a reader sees afterwards, and the nine decisions it needs from the owner |
| [`preview.py`](preview.py) | The offline preview: one line of a private note, as the team would read it, and the one request that would share it |
| [`fixture/`](fixture/) | An invented organisation: Alice's private notes, with a private source and a link to a private note, and the Platform team's vault |
| [`preview_test.py`](preview_test.py) | The preview checked on files alone |
| [`run.py`](run.py) | The same cases through a real server: a copy by hand, a previewed share, a correction, a departure |

## See a preview

Python 3.11 or later, standard library only. From the root of the repository:

```sh
python3 design/sharing/preview.py --as alice --note projects/peregrine.md
python3 design/sharing/preview.py --as alice --note projects/peregrine.md \
    --line ab17905c6c29 --text "Peregrine exports go through the blue queue" \
    --category decision --date 2026-11-30 --where "platform planning 2026-12-09" \
    --to team/platform --into projects/peregrine.md --client "share-preview 1"
```

The first command lists the lines of Alice's note with their ids. The second previews
sharing one of them, with the words, the category and the date typed: the preview takes
none of them from the line. It prints the line as the team would read it, who reads that
vault, what stays private and what cannot be recalled, and ends with the `note_append`
request that would make the share. It writes nothing under the root and sends nothing
(Python may cache bytecode beside the scripts; `python3 -B` stops that). Try the words of
line `1bf1d4d38ea5`, `--text "The green queue is retired once [[Vendor renewal]] closes"`,
which link to a private note: the preview is blocked and holds no request, and the exit
status is 2. `--json` prints the whole preview (what it says about recall and afterwards
included), and `--root` names another root. `--client` names the client that will send
the request, as it names itself to the server: the author id on the line depends on it.

## Run the checks

```sh
python3 design/sharing/preview_test.py
cargo build --manifest-path rattle/rust/Cargo.toml --locked -p exograph
python3 design/sharing/run.py --binary rattle/rust/target/debug/exograph
```

`preview_test.py` needs no binary. `run.py` needs git and an Exograph binary, and uses
`target/release/exograph` when none is named. It copies the fixture to a temporary
directory, talks to the server over MCP stdio as each person and agent in turn, and ends
with `PASS`. No model, key or network. It takes a few seconds. It compares dates with
today's, so a run that crosses midnight can fail.

CI does not run these.

## The four cases

| Case | Without a binary (`preview_test.py`) | Through a server (`run.py`) |
|---|---|---|
| A private source | The request cites nothing, and holds only what the sharer typed. Whichever line is selected and whatever the private note says, the same typed fields make the same request | Citing the source by hand is refused today. After the share, no file of a vault that others read holds a private word, and no other caller finds one by search. A line that was written by hand in a working session, edited out together with another change to the note, and written again is served to every reader of the team vault as the first write's; what that session had read is its evidence for those who read the sharer's vault, and stays out of every other reader's answers. The preview blocks a line the write log holds |
| A hidden link | A link or pointer to a note or line the team vault does not hold blocks the share, in every spelling, and so does a link the preview cannot be sure of. A link by the path of a team note is shown with what it opens | By hand, the private title reaches the team today. Previewed, a link by path opens the team's note for a teammate, and a pointer to the team's own line supersedes it |
| A cancelled copy | A preview changes no file and needs no right to write. A blocked preview holds no request | After the previews, every file under `vaults/` is as it was and a teammate finds nothing. A note that changed after the preview is not written |
| A colleague who leaves | The readers listed follow `exograph.toml`, alone and as pairs. A sharer who left shares nothing | The reader who leaves loses the vault in new sessions, and keeps a note of their own. A new session of theirs is refused a write there, in the words a vault that never existed gets. The sharer who leaves stays the author of the line. A later member reads it. A server that was running before either left still reads and writes |

After a confirmed share `run.py` compares bytes, not words: the note is the old note
with the previewed line added, the author record and the one new log line are the bytes
expected (the log line with the vault's next order and a time within the call), and no
other file under `vaults/` changed. It then asks all 25 callers of the fixture (each
person and agent alone, and each agent acting for each other identity; one agent has a
ceiling, so that acting through it is not the same as acting alone). The server must
say it serves that whole chain, reading and writing the vaults the reach model gives it.
Those the preview listed read the note as it is on disk, whole, with the line as
previewed; the others get the answer of a vault that never existed, or no server; every
search covers exactly the vaults the caller reads; and no answer to a caller who does not read Alice's vault,
nor any answer about the team's note, holds a private word, line id, date or place, in
its text or in anything else it carries. The same is asked after the departures. Both times the answers (who the
server says it serves, both notes or their refusals, and 17 searches) are kept whole and
must come back identical with the index deleted and rebuilt.

`run.py` also proves its own checks: the copy by hand fails the check for private
words, the previewed request sent from a session that has read a private note fails
the check on what was served, and a private place put into the metadata of an answer,
its text unchanged, fails the check on answers.

## What the prototype is not

- It does not share anything. `run.py` sends the request, to a temporary copy only.
- It previews for a person on a local root, over stdio. A hosted server gives the
  author another id (`identity_trust: credential`).
- It takes nothing from the selected line: the sharer types the words, the category
  and the date. It says whether the words are an excerpt of the line, and warns when
  other notes of the sharer point at it.
- It is narrower than the server. It blocks a link that is not the path of a team note,
  a code anchor, a date in brackets, a destination that does not exist yet, a note with
  a fenced code block, a character that is hard to see, a category other than
  `decision`, `rule` or `supersedes`, and a line the team vault or its write log
  already holds. It is still a second program: the server can refuse a request it lets
  through. A refusal for what the request says writes nothing; a write that fails
  part-way can leave the line in the team vault's write log (`PROPOSAL.md`).
- It follows no symbolic link, as the server's index does not, and takes a vault only
  by its exact name.
- `PROPOSAL.md` lists the rest under Limits.

The names follow the team handoff of #402 (`eval/team_turnover/`) and the team example
of #401: Alice, Bob and Cara in Platform, Ivy outside it, `alice-assistant` owned by
Alice, `release-bot` and `build-bot` owned by the team.
