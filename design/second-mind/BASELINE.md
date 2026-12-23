# Baseline: what the inspector does today

The question of issue 371 is whether a first-time visitor can tell who decided what and
see how it changed. This is what the present UI takes to show that, measured before
either prototype existed. It counts steps on one path. It does not say what a person
would find or understand: `PROTOCOL.md`, which comes with the prototypes, is for that.

## The questions

The story is the one of issue 365. Alice records a Thursday launch, her agent Scout infers
a reason, and Alice moves the launch to Friday.

| | Question | Answered when one item of the page shows |
|---|---|---|
| Q1 | Which day is the launch? | "The launch is Friday" |
| Q2 | Who decided that? | That line, and Alice's name with it |
| Q3 | What was it before? | The Friday line, and the Thursday line in the same item or another |
| Q4 | Is the reason confirmed? | The reason, and with it "inferred" or "not confirmed" |
| Q5 | What does the source say? | The text of the release check |

An item is one list row, option, article or panel section. Alice's name elsewhere on the
page, such as the signed-in person's, does not count.

## Result

Measured on 2026-12-23 at `58a25c57b`, with a debug build of `exograph 0.1.0
--features ui`, headless Chromium 161 and a 1440 by 900 window. A step is one click.

Path: 1. the vault; 2. the folder `projects`; 3. the note Launch; 4. the line Friday;
5. Open in Inspector; 6. the line Friday again.

| Question | Steps from the opening page |
|---|---:|
| Q1 Which day is the launch? | 3 |
| Q2 Who decided that? | 3 |
| Q3 What was it before? | 3 |
| Q4 Is the reason confirmed? | 3 |
| Q5 What does the source say? | Not shown on this path |

- **The opening page answers none of the five.** It shows one vault and a note count. The
  visitor has to pick the right folder and note without a sign that a decision changed.
- **A citation is not a link.** The Inspector names "Release check" as text
  (`ui/src/provenance/Lineage.tsx`), so the source cannot be opened from the line it
  supports. The path from a claim to its evidence stops at a title.
- **The line has to be chosen twice.** Open in Inspector does not carry the line chosen
  in the Atlas.

Measured again the same day after #373 had given the Inspector its Why panel, on `main` at
`4afd10867`: the table is the same. The second point no longer holds, because a cited source
now has an Open source link.

Both prototypes have to beat this: Q1 to Q3 on the opening page, Q5 from the line, and one
action back to where the visitor was.

## Run it again

```sh
(cd ui && npm ci && npx playwright install chromium-headless-shell && npm run build)
cargo build --locked --features ui --bin exograph
node design/second-mind/check/baseline.mjs
```
