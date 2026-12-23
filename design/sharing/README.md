# Show teammates exactly what will be shared

Design work for issue 421: can I move a decision from my private notes into the team
safely? Nothing here is built into the product, and no tool, route or policy changes.

| File | Holds |
|---|---|
| [`PROPOSAL.md`](PROPOSAL.md) | The proposed share, what cannot be recalled, what a reader sees afterwards, and the eight decisions it needs from the owner |
| [`preview.py`](preview.py) | The offline preview: one line of a private note, as the team would read it, and the one request that would share it |
| [`fixture/`](fixture/) | An invented organisation: Alice's private notes, with a private source and a link to a private note, and the Platform team's vault |
| [`preview_test.py`](preview_test.py) | The preview checked on files alone |
| [`run.py`](run.py) | The same cases through a real server: a copy by hand, a previewed share, a correction, a departure |

## See a preview

Python 3.11 or later, standard library only. From the root of the repository:

```sh
python3 design/sharing/preview.py --as alice --note projects/peregrine.md
python3 design/sharing/preview.py --as alice --note projects/peregrine.md \
    --line ab17905c6c29 --to team/platform --into projects/peregrine.md \
    --where "platform planning 2026-12-09"
```

The first command lists the lines of Alice's note with their ids. The second previews
sharing one of them. It prints the line as the team would read it, who reads that vault,
what stays private and what cannot be recalled, and ends with the `note_append` request
that would make the share. It writes nothing and sends nothing. Try line `1bf1d4d38ea5`,
which links to a private note: the preview is blocked and holds no request, and the exit
status is 2. `--text` replaces the words, `--json` prints the whole preview, and `--root`
names another root.

## Run the checks

```sh
python3 design/sharing/preview_test.py
cargo build --manifest-path rattle/rust/Cargo.toml --locked -p exograph
python3 design/sharing/run.py --binary rattle/rust/target/debug/exograph
```

`preview_test.py` needs no binary. `run.py` needs git and an Exograph binary, and uses
`target/release/exograph` when none is named. It copies the fixture to a temporary
directory, talks to the server over MCP stdio as each person and agent in turn, and ends
with `PASS`. No model, key or network. It takes a few seconds.

CI does not run these.

## The four cases

| Case | Without a binary (`preview_test.py`) | Through a server (`run.py`) |
|---|---|---|
| A private source | The request cites nothing, and no word that only the private vault holds is in it. Whatever else the private note says, the same request is made | Citing the source by hand is refused today. After the share, no file of a vault that others read holds a private word, and no other caller finds one by search |
| A hidden link | A link or pointer to a note or line the team vault does not hold blocks the share, in every spelling. One the team holds is shown with what it opens | By hand, the private title reaches the team today. Previewed, a link the team can open resolves for a teammate, and a pointer to the team's own line supersedes it |
| A cancelled copy | A preview changes no file and needs no right to write. A blocked preview holds no request | After the previews, every file under `vaults/` is as it was and a teammate finds nothing. A note that changed after the preview is not written |
| A colleague who leaves | The readers listed follow `exograph.toml`. A sharer who left shares nothing | The reader who leaves loses the vault in new sessions, and keeps a note of their own. The sharer who leaves stays the author of the line. A later member reads it |

`run.py` also proves its own checks: the copy by hand fails the check for private
words, and the previewed request sent from a session that has read a private note
fails the check on what was served.

## What the prototype is not

- It does not share anything. `run.py` sends the request, to a temporary copy only.
- It previews for a person on a local root, over stdio. A hosted server gives the
  author another id (`identity_trust: credential`).
- It takes apart only a line in the form `note_append` writes. Any other line is shared
  as words the sharer types.
- Its checks on the words are wider than the server's, so that words it lets through
  are written as shown. It blocks some words the server would accept.
- `PROPOSAL.md` lists the rest under Limits.

The names follow the team handoff of #402 (`eval/team_turnover/`) and the team example
of #401: Alice, Bob and Cara in Platform, Ivy outside it, `alice-assistant` owned by
Alice and `release-bot` owned by the team.
