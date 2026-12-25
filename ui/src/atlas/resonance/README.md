# When separate evidence reinforces a claim

Five agents that repeat one source are one origin. This folder tells that apart from a
second origin, and answers the second with a short ring of ink. A new note blooms with
spokes (`../growth.ts`); a reinforced claim gets concentric rings and keeps one ring for
each separate origin, up to four.

Nothing here calls the server, writes a note or changes a claim's `#stated`, `#inferred` or
`#hunch`. `../liveOverlay/` uses it for live
writes.

## Use it

```tsx
import { classify, Resonance } from '../atlas/resonance';

const resonance = useMemo(
  () => classify({ claim, reads, links, partial: loading, asOf }),
  [claim, reads, links, loading, asOf],
);
return <Resonance resonance={resonance} />;
```

| Export                                  | Use                                                                      |
| --------------------------------------- | ------------------------------------------------------------------------ |
| `classify`                              | The classification: origins, and what each line does. Pure               |
| `Resonance`                             | The mark and its words as a button that opens the explanation            |
| `ResonanceMark`, `ResonanceExplanation` | Each part alone                                                          |
| `useArrival`                            | When the ink plays, and for which origins: for a view that draws its own |
| `arrivals`                              | The origins that are new between two classifications                     |

**What to load.** Everything is asked for as the viewer, so what they may not read never
arrives.

1. `read` the claim's note at `detailed`, with `max_lines: 2000`.
2. `links` for the claim, `kind: ["relation", "anchor", "evidence"]`, `direction: "both"`,
   `depth: 1`, all pages.
3. `classify`. For each gap `unread`, `read` the note at `to`. For each gap `unlinked`, ask
   `links` for the line at `at`, with `direction: "out"`. Repeat until a round brings nothing
   new. A line the server cut stays `unlinked`, and #653 follows eight steps at most.

Set `partial` until that is done, and when a call failed or was cut. The first loaded
classification is what later ones are compared with, so loading plays nothing. When a view
opens because of the news, pass the earlier classification as `before`.

## What counts

The rules are those of [source-lineage](../../../../examples/source-lineage/README.md) (#653),
and the tests hold `classify` to the answers recorded there.

- An **origin** is a source document, a code file or a whole commit where `src` citations and
  code anchors end. Paths, spans, versions and writers of one document count once. The same
  text saved under two names counts once as well, which #653 does not do.
- A claim is **reinforced** when it is current and two or more origins are behind it.
- Only lines with an explicit link take part: those the claim cites, and those that endorse
  or contradict it. Likeness of words is never used.

| State           | The line                                                                           |
| --------------- | ---------------------------------------------------------------------------------- |
| `independent`   | brings an origin that is not counted yet                                           |
| `repeated`      | leads only to counted origins                                                      |
| `endorsement`   | agrees and cites nothing                                                           |
| `contradiction` | contradicts the claim. It is shown, and lowers no number                           |
| `uncertain`     | brings no new origin, and its citations stop short, run in a circle or are missing |
| `not-current`   | was replaced, ended or removed, or has not started                                 |

An endorsement that cites an origin is `independent` or `repeated` by that origin. Unlike in
#653, an `endorses` pointer is never followed to what it endorses, because agreement is not
evidence.

## Try it

From `ui/`, after `npm ci`:

```sh
npx vitest run src/atlas/resonance
npm run dev   # then open http://localhost:5173/src/atlas/resonance/example/index.html
```

The page needs no server and holds only made-up notes. Its buttons add copies, a separate
visit, a burst, disagreement and a source the reader may not see, with the ink or under
reduced motion.

## What the records cannot say

- A source that draws on another without a recorded link counts as its own origin. So do a
  commit and a file changed in it. Two origins are recorded apart, not proved independent.
- A citation resolves to today's text. That a source was edited shows only when a line's
  writer was served another version of it (`evidence`), or when answers straddle the edit.
- A source that is missing and one the reader may not see look the same, on purpose. The
  explanation gives neither a name nor a number.
- A line that cites one note by two titles is taken for one with a link missing
  (`unlinked`), so it plays no ink. A contradiction of a supporting line is not looked for.
