# First run (#374)

**welcome-1.** Can I open a fresh root, try a sample decision, see what
changed and reset it by keyboard without modifying anyone's memory?
Can I then find how to connect an assistant or bring my own Markdown,
and get back to the Atlas?

Run `cd ui && npm test -- src/welcome` and `npm run e2e -- welcome.e2e.ts`.
The browser fixture uses two people in an invented organisation. One has
no notes in reach. The other's private note must stay invisible and the
vault files must be byte-identical after the sample. The second person
should land on their existing Atlas. A refused or unavailable server
must never be presented as an empty root.

**welcome-2.** Starting from a new root, can I get a first decision of my own saved, see it
arrive on the Atlas without a reload, and tell an empty memory from one that is filtered,
refused or out of reach? (#766)

Run `cd ui && npm test -- src/atlas/first-memory.test.tsx` and
`npm run e2e -- first-five-minutes`. Before #766 the first and the Atlas journeys of the
second fail: a new root's Atlas did not say how to have a first note saved, nor that one had
arrived. The journey of the published quickstart passed already. It runs the commands of
`site/start/` in a clean profile, and the tests make an assistant's tool calls themselves. No
model runs. A root with notes, sources or unreadable files keeps the Atlas it had, and hidden
notes never ask for a first one.

A root made with `exograph init --repo .` is a new root too (#809). Before that issue its
Atlas had no prompt, no way to Setup and no sample, so the tests of "a memory with a repository
and nothing else" and the journeys "made with a repository" fail there.

**welcome-3.** Can a first-time or returning user follow a changed decision in a clearly
labeled disposable local project — choosing an action, following the correction to dependent
work, inspecting why the old inferred answer no longer holds (including distinguishing a
missing record from a negative result), reading an accessible text alternative, and reopening
the walkthrough in a populated root — without modifying real vaults or leaking sample items
into recent items? (#973)

Run from the repository root:

```sh
(cd ui && npx vitest run src/welcome/Sample.test.tsx src/welcome/Welcome.test.tsx)
EXOGRAPH_BIN="$PWD/target/portable/debug/exograph" \
  node --experimental-strip-types ui/src/welcome/check-walkthrough.mjs
```

Running `check-walkthrough.mjs` with `EXOGRAPH_BIN` pointed at a binary built from
`da96ac42a` fails because `/atlas?walkthrough=1` does not open the walkthrough and the
three-step controls, evidence comparison and accessible text alternative do not exist
there; both commands pass after #973. No model runs.
