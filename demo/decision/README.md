# Why did we wait 30 seconds?

Mara decided how long a webhook client waits before it tries again, and pinned the
decision to the function that did it. Since then others have edited the function, renamed
it, moved it and removed it. Ines was not there. Can she still find Mara's reasons, and
see that the code under them changed?

```sh
cargo build --release --locked --manifest-path rattle/rust/Cargo.toml -p exograph
python3 demo/decision/run.py    # or --binary PATH
```

It needs Python 3.9 and Git 2.29 or later, takes a few seconds, and uses no network, model
or account. It works in a temporary directory. The people, the company and the code are
made up.

## What Ines finds

She searches the notes for decisions with “failed webhook” and gets one, in
[`retries.md`](root/vaults/org/retries.md). From there she can read:

- **the reason**: the gateway blocks a sender that calls more than twice a minute;
- **the author**: Mara, on 2026-03-02;
- **the evidence**: [`gateway-limits.md`](root/vaults/org/sources/gateway-limits.md);
- **the alternative** Mara turned down: doubling the wait each time;
- **the code as it was**: `return 30`, read from the pinned commit.

These answers are the same at all seven revisions, even after the function is gone.
What changes is the drift of each pin.

| Revision | What happened to the code | Decision, pinned to the function | Alternative, pinned to lines 6–7 | Correction |
|---|---|---|---|---|
| `pinned` | Mara writes `retry_delay` | `none` | `none` | |
| `shifted` | Theo adds a function above it | `none` | `changed` | |
| `documented` | Theo adds a docstring | `changed` | `changed` | |
| `doubled` | Theo doubles the wait each time | `changed` | `changed` | written: `none` |
| `renamed` | Nadia renames two functions | `gone` | `changed` | `gone` |
| `moved` | Nadia renames the file | `gone` | `gone` | `gone` |
| `removed` | Theo removes the function | `gone` | `gone` | `gone` |

## Drift asks for a review. It does not decide one.

- At `shifted` the alternative's pin says `changed` although nobody touched the function.
  Lines 6–7 now hold something else.
- `documented` and `doubled` get the same `changed`. The first leaves the decision right
  and the second goes against it. Only a person reading the code can tell.
- After `doubled`, Theo writes [the correction](correction.json): the gateway was once down
  for five minutes, and tries 30 seconds apart gave up after two. That line, not the drift,
  replaces Mara's decision. Her line stays in the note, unedited. Exograph now reports it
  as valid until 2026-06-09 and replaced by his.
- The correction's own pin is `gone` from `renamed` on, and the correction still stands.

The script then runs all seven revisions again without the correction. The drift is the
same, and Mara's decision is never replaced.

## Renamed, or removed?

`gone` means that the path or the symbol is not at the head. Exograph records a delete and
an add, and does not say that one became the other. The script lists what the same commit
added as leads to check. If one of them has the same name, it lists only that one.

- At `renamed`, `retry_delay` went and both `wait_before` and `send` came. Nothing recorded
  says which one it became, if either. (It was `wait_before`.)
- At `moved`, each lead is lost with `retry.py`, and the same name turns up in `delivery.py`.
- At `removed`, `wait_before` is gone with no new lead. The only lead left is `send`, which
  is the wrong one.

`unresolved` is different: nothing could be compared, so it does not say that the code
changed. [`open-questions.md`](root/vaults/org/open-questions.md) has the two cases, a
repository that this root does not have and a commit that the mirror does not have. Both
stay `unresolved` at every revision.

## How it works

- [`history.fi`](history.fi) is the whole Git history as text. `git fast-import` turns it
  into a bare mirror, with the same commit ids every time. The mirror holds all seven
  commits from the start, and only its branch moves. So nothing has to be cloned, and
  binaries that cannot fetch a local repository
  ([#348](https://github.com/bigthonk/exograph/issues/348)) run it too.
- [`root/`](root) is the memory before the correction. The two notes were written with
  `note_append`, and their lines carry two dates: when they were written, and at the end
  when the decision was made. The two sources were added by hand and are there from the
  start, the June one too.
- [`run.py`](run.py) moves the mirror's branch one revision at a time, runs
  `exograph sync --no-fetch`, and asks each question in a new process as Ines.
- [`expected.json`](expected.json) is the answer key: drift, locations, authors, commits and
  replacement at each revision. The words are checked against the committed files. Any
  difference stops the script with an error.

[Contract §4.3](../../docs/CONTRACT.md) defines anchors and drift.
