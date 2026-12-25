# A hosted write in views that are already open

An agent writes through one authenticated HTTP session. Alice has Activity and the Atlas
open in a browser, signed in to the same server with another credential. These journeys show
that the write reaches both views, with its author and without a reload (issue 720).

Everything is real but the network between Alice's browser and the server, which is a relay
on loopback that a journey can cut. Each journey makes a root in a temporary directory from
the invented vaults of `../support/vaults.ts`. No account and no outside service is used.

## Run it

From the repository root, on the portable Rust build:

```sh
(cd ui && npm ci && npx playwright install chromium-headless-shell && npm run build)
cargo build --locked --manifest-path rattle/rust/Cargo.toml --package exograph \
    --bin exograph --features ui --target-dir target/portable
cd ui
EXOGRAPH_BIN="$PWD/../target/portable/debug/exograph" E2E_STRICT=1 \
    npx playwright test -c e2e/playwright.config.ts --project=hosted hosted-memory.e2e.ts
npx vitest run e2e/hosted-memory    # the verdict and the relay by themselves
```

`ui/scripts/check-web.sh`, which CI runs, includes them. They run in the `hosted` project
alone. The same traces and reports as for the other journeys are left behind, with the same
warning: they hold sign-in tokens ([`../README.md`](../README.md)).

## What each journey shows

| Journey                                                      | Shows                                                                                                                                                                                                                                                           |
| ------------------------------------------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| reaches Activity and the open Atlas … as a new linked note   | Activity names the agent and whom it writes for, as the vault's author record does. The map lists the note and its link, names the writer as it grows, and paints the note's name after its animation is over                                                   |
| reaches them as a line too …                                 | A line joins a note that was there. The map counts it, and the pulse is round that note, not the one selected                                                                                                                                                   |
| a missing animation and missing data are told apart          | With the graph withheld, the pulse is painted and the line is not there: `data missing`. With Live firing off, the line is there and nothing moves: `animation missing`. The same verdict when the map is see-through while the pulse is painted                |
| made while the connection was lost …                         | The relay is cut, the agent writes, and the views catch up when it is mended. The server then sends the same event again, on the stream and in the history that Try again loads: one step, one row, no second pulse. The next write arrives over the new stream |
| is replayed from the trace …                                 | Replay paints the write again. The page calls nothing, no call is recorded, and the vault files, the write log and Activity stay as they were                                                                                                                   |
| … a restart whose index starts from nothing                  | The server stops, its index is deleted, and another starts on the same root while the views stay open. The agent writes at once, in a new session, to a root of 1,200 notes                                                                                     |
| stays out of the views of a person who cannot read its vault | Bob has both views open too. The write is in no page, painted text, answer, live event or trace history of his. The same agent's write to a vault he reads is in both views                                                                                     |

`delivery.ts` decides between the verdicts, data before animation. `recorder.ts` watches
from inside the page: the events it receives, the text and pulses its map shows, and
when its document first holds a row.

## Timings

Every arrival is annotated in the report (`latency (hosted write)`), in two halves:

- **append→index**: from sending the `note_append` until `GET /api/activity` lists the write
  to a reader that asks again 10 ms after each answer. It includes the append itself, whose
  own time is given beside it. The index had the write earlier than it was seen there, by at
  most the time given with it.
- **index→Activity** and **index→Atlas**: from then until the open view's document holds
  the write. The page reads again 250 ms after a write's event, then at 2, 6 and 15 seconds
  ([design spec 8.6](../../../docs/ui/DESIGN.md)), so about 300 ms is what to expect.

The restart journey also reports how long after its start the server listed the write. The
numbers are measurements, not budgets. A journey fails when one of its waits passes 30
seconds, not when a write is slow.

## What a hosted server does not do

- **It pushes no event for another person's agent**, even for a write to a vault both read.
  `GET /api/events` and `GET /api/trace` carry a person's own calls and those of agents they
  own (design spec 8.6). Bob's open views show such a write when they next read: when his
  window gets the focus, after a write by an agent of his own, or when a lost connection comes
  back. No pulse marks it, and nothing tells him when it is made.
- **A line on an existing note has a pulse, and no growth mark.** Growth counts new notes and
  links. With Live firing off, such a write changes the map without any movement.
- **A new note has no pulse.** The map does not hold it yet when the event comes, and its
  growth is the one highlight of that write.

Every `/api` route that the open views call is served in hosted mode. Each journey lists what
they were answered in its report (`routes`), also when it fails, and none passes when a route
is `unsupported`. `POST /api/links` may say first that a new line is not indexed yet; the first
journey waits for its answer.
