# Changed positions and past predictions

**Evaluation question (#688).** When did a position change, on what evidence, and what came of
what was predicted?

`reflect` works out cards from `read` answers, and `ReflectionCards` shows them. The
timelapse ([`../playback`](../playback/README.md)) mounts them.

```tsx
import { currentDay } from '../provenance';
import { ReflectionCards, reflect } from '../timeline/reflections';

// `reads`: answers of `read` at `verbosity: 'detailed'`, of any notes, in one or more spans.
const day = currentDay(reads.flatMap((read) => (read.lines ?? []).map((line) => line.written)));
const reflections = reflect({ reads, today: day });

<ReflectionCards reflections={reflections} viewer={session.caller.actor} />;
```

[`example/OrchardExample.tsx`](example/OrchardExample.tsx) is that over notes of an invented
orchard, as a real server answered them.

## What each card needs

| Section                           | Holds                                                                               |
| --------------------------------- | ----------------------------------------------------------------------------------- |
| Changes of position               | A `#stated` line and a `#stated` line that replaced it (`superseded_by`)            |
| Predictions and outcomes          | A dated `[prediction]` and at least one `[outcome]` that counts                     |
| Outcome not known                 | The other predictions, with the outcomes that do not count and why                  |
| Not shown as a change of position | Replacements by, or of, an inference; of the same words; without evidence; not read |

**Whose change it is.** "ada revised what they stated" needs both lines to be ada's own: written
by a person, with an author record, and `#stated`. When ben replaced ada's line, the card says
that this does not show that ada changed their mind. When an agent wrote a line, or no record
says who did, only "the recorded position changed".

**Evidence.** A source that the server cannot find (`resolved: false`) is called unavailable. The
server does not say whether it was taken out, renamed or never there. A person's own statement
stays a card then, since the statement itself shows what they held. A line that somebody
else wrote down, and an outcome, need something that can still be opened, or the marker of an
owner's own call. What the server cut from a line is not known, and does not count.

**Dates.** "Known" is the stamp, the day the line says it was written down. "Effective" is
`valid`, and "Observed" the observation date. They are read by the rules of the
[comparison](../README.md), and none is filled from another.

**Disagreement.** A `[contradiction]` of a line on a card is shown until a `#stated` line that counts replaces it
or its own dates are over. An objection to a line that was itself replaced stays: nothing records
whether the replacement answers it. When the line replaced was an outcome, the card shows only the
outcome that stands, says that the objection is to an earlier one, and does not call its verdict
disputed for that.

## How to write a prediction and its outcome

The contract leaves categories open, so this is a convention of these cards:

```
- [prediction] @effective[2026-09-01,2026-10-01) September fills 40 crates #stated … (2026-06-01)
- [outcome] partly fulfilled: 31 crates, for [[Orchard forecasts#^72f7b53cb2f9]] #stated … (2026-09-30)
```

- `@effective` on a prediction is the period it is about. Without one, the card says that it names
  none.
- An outcome points at its prediction by line id. One that names no prediction read is listed at
  the end.
- A verdict is read only from the start of the outcome: `fulfilled:`, `partly fulfilled:` (or
  `partially`), `not fulfilled:` or `unclear:`. The cards repeat it and judge nothing. Two that
  differ are said to disagree.
- An outcome counts when it is `#stated`, has evidence, and is dated neither after today nor
  before the prediction. Of a corrected outcome, the line that stands today counts.
- A prediction may be a `#hunch`: it is shown as marked.

## Limits

- It knows the lines it is given. A change, an objection or an outcome in a note that was not read
  is not there. Notes read only in part are named.
- Two lines that differ without a `[supersedes]` line are no change here, however they read.
- Why somebody changed position is only what the later line says and cites.
- It reads today's vault, as the comparison does: an edited line shows as it reads now.
- An `[endorsed]` line changes nothing: an inference that a person endorsed is still withheld as
  the writer's inference.

It asks the server nothing and stores nothing, so it shows no more than the caller's own `read`
answers hold. It is text and links, with no motion and no state.

## Check it

```sh
cd ui
npx vitest run src/timeline/reflections
```

To hold the example against a server, build one and ask again:

```sh
cargo build --manifest-path rattle/rust/Cargo.toml --locked -p exograph
cd ui
node src/timeline/reflections/example/capture.mjs ../rattle/rust/target/debug/exograph --check
```
