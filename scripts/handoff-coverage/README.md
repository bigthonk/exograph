# Can the successor still check the team's decisions?

A shared decision stays visible after its author leaves. The source that explains it may not:
it can sit in a vault that only the departing member reads. `coverage.py` reads the decisions
you choose as both people, while both still have access, and says which ones the successor
can check for themselves.

It needs Python 3.9 or later and an Exograph binary. It calls only the `status`,
`read` and `links` tools. It uses no model, and it changes no note, membership or permission.

## Run it before you remove anyone

This is a step before [When someone leaves](../../examples/team/README.md#when-someone-leaves).
Use it on a local root you run yourself, or on a copy of one. **Get the consent of both people
first.** A local server believes the name it is started with, so nothing technical stops you
from reading as someone else.

1. Give the successor their access, as you would anyway, and keep the departing member's.
2. List the shared decisions as the departing member, and choose the ones that matter. Take `vault`, `note` and
   `line_id` from each hit. If the answer says `more`, ask again with its `cursor`.
   If it has `partial`, `cut`, `unindexed` or `skipped`, decisions may be missing from it: sync
   the root, or search one vault or folder at a time (`vault`, `path`).

   ```sh
   exograph call --root "$ROOT" --as person:alice search \
     '{"query":".","mode":"regex","scope":["notes"],"kind":["decision"],"vault":["org","team/*"],"limit":200}'
   ```

3. Run the check from the repository root, with one `--decision` for each line.

   ```sh
   python3 scripts/handoff-coverage/coverage.py --root "$ROOT" \
     --departing person:alice --successor person:bob \
     --decision team/platform decision.md 0123456789ab --out ../handoff
   ```

   Add `--binary <path>` if `exograph` is not on your `PATH`. `--out` is a new folder outside
   the root. Only your account can open it.

4. Work through `operator.txt` with the departing member, then remove their access.

| File | For | What it says |
|---|---|---|
| `successor.txt` | The successor | Which selected decisions opened, and which of their references open |
| `operator.txt` | You | The same decisions compared for both people, and what a person should do next |

Give the successor `successor.txt` only. `operator.txt` says where the departing member can see
more, which is itself private. Neither file quotes a note, a source title or a private path. To
see what a gap is about, the departing member can run [`why.py`](../../examples/why/README.md)
on the line as themselves.

| Exit status | Meaning |
|---|---|
| 0 | Every selected decision has references, and all of them open for the successor |
| 1 | A person should look at one or more decisions |
| 2 | The command was not valid, and nothing was read |
| 3 | Something could not be read, so the check is incomplete |

## What the answers mean

| For the successor | Meaning |
|---|---|
| Can be checked | Every recorded source and code reference opens |
| Can be checked in part | At least one opens and at least one does not |
| Can't be checked | None opens, or the line records none |
| Not established | A reading failed. This says nothing about the evidence |

A selected decision that does not open for the successor is left out of `successor.txt`, which
never says how many there were. `operator.txt` names each one.

A session that does not start is reported as such. The usual cause is that the person is not in
`exograph.toml`. `exograph call --root "$ROOT" --as person:alice status` prints the reason. If the
departing member is already out, don't add them back for this check.

`successor.txt` is made only from what the server answers to the successor, and is written before
the departing member's session starts. So it can't hold a private title, a source's text or a
count of hidden notes.

## Limits

- "Opens" means that the server served the reference. The check does not judge whether it
  supports the decision, or whether the place in it (`@m4`) exists. A person does that.
- Only lines recorded as `[decision]` are judged, and only recorded evidence counts: `src:` citations and `code://` anchors. A note mentioned in the
  text of a line is not checked.
- `note_append` refuses a citation of a note in another vault. Evidence that stayed private
  shows up in two ways: as a citation written by hand that does not resolve, or as a note that
  was served to the writer and that only the departing member can see on record. Being served a
  note does not show that the writer used it.
- The check sees what these two people see. Evidence that only a third person can open looks
  like evidence that does not exist.
- To the successor, a note out of reach and a missing one look the same. That is
  [the contract's rule](../../docs/CONTRACT.md#73-who-reaches-what), and the report keeps to it.
- Each person is read directly, without an agent. An agent with a `ceiling` may reach less.
- A decision in a note of more than 2,000 lines is reported as not established.
- A session is stopped after five minutes, and what it had not read is not established. Choose
  fewer decisions for each run if that happens.
- The two sessions run one after the other. If a decision's note or an
  open source changes in between, the check says so and is incomplete.
- Apart from a later line that replaces a decision, the check does not say whether it still holds.
- An answer that does not have the shape in [the contract](../../docs/CONTRACT.md) of this
  checkout counts as not read. Use a binary of the same version.
- Each session is held to the vaults that its own `status` answer lists for the person. An
  answer that names a note or a vault outside them counts as not read. If that `status` answer
  was cut, nothing of the session counts as read.
- These are ordinary server sessions. They may fetch the repositories in `exograph.toml` and
  update `index/`. Hosted servers are not supported.

## Tests

```sh
python3 scripts/handoff-coverage/coverage_test.py     # no binary needed
cargo build --manifest-path rattle/rust/Cargo.toml --locked -p exograph
python3 scripts/handoff-coverage/rehearse.py          # a few seconds; ends in PASS
```

`rehearse.py` plays [the team turnover](../../eval/team_turnover/README.md) on a temporary root,
with invented people and notes. It covers shared evidence, private-only evidence, a successor who
already has access, removed access and a session that is not available. In every run it looks for
planted private words in both files and in the output, and compares the notes and `exograph.toml`
with what they were. It also empties the private vaults and expects the same `successor.txt`,
byte for byte. CI does not run these tests.
