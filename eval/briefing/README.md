# A daily briefing (#415)

A person comes back to a project the day after a correction was written down. What needs
their attention since the last visit?

**briefing-1.** Does the first page say which decisions changed since my last visit, and
which inferences, questions and evidence of this project still wait for a look?

**briefing-2.** Can I tell a decision that somebody wrote down late from one that takes
effect today? The first applied all along and I may have acted on the old value. The
second was known and only starts now.

**briefing-3.** When the page could not read everything, does it say so, instead of
showing a short list as if it were the whole of it?

**briefing-4.** Can I mark one item as seen, open its evidence, and come back to where I
was without searching for it again?

**briefing-5** (#695). After a night in which agents worked in several vaults, does the
first page show what changed in the whole memory, by whom, and how much of it was read? And
is it all still there when I leave in the middle and come back?

**briefing-6** (#702). Can I get from the briefing to an older line of the project that
bears on what was just decided, see it on the map, and come back to it? And does a day
without one leave me alone?

**briefing-7** (#702). Can I look back on the project's week and year from the briefing, see
what each claim rests on, and look at a public picture of it without saving or sending
anything?

## The root

`root/` is an invented organisation, Harbor Works, with one person, Alice, and her agent,
Scout. It reuses the late correction of `eval/time_axes` (the refund limit raised to 80
euros on a call on 13 February 2026, from the 16th, and written down on 10 March) and adds
what a briefing has to keep apart from it. Every stamp is typed into the notes, so the
answers are the same on every run. The reader's day is 11 March 2026, and the last visit
was on the 9th.

| Line | Written down | Applies | A briefing for 9 to 11 March says |
|---|---|---|---|
| Refund limit is 80 euros (`[supersedes]`) | 10 March | from 16 February | added late: not a change that starts now |
| Harbor ships on Saturdays too | 2 March | from 11 March | in effect from today, written down earlier |
| Parcels leave from the Quay warehouse | 10 March | from 1 April | written down now, starts later |
| The desk opens at eight (folder `ops`) | 10 March | from 10 March | new, and outside the `decisions` project |
| Refund limit is 50 euros | 2 February | 2 to 16 February | shown only as what the correction replaces |
| Box supplier is Oak and Sons | 5 February | no date | nothing: old |
| Courier is Swift | no stamp | from 2 February | cannot be placed in time: counted, not listed |

The notes also hold an open `[question]`, a `[contradiction]` that disputes the courier
line, an `#inferred` line and a `#hunch` by Scout that nobody endorsed, a hunch in Alice's
personal vault, and a decision that cites a source note that does not exist. Two `[fact]`
lines of the `ops` folder are dated to a month, one by `@effective:2026-02` and one by its
observation date alone. They are in no group, and pin that the server answers the start of
an effective range as a day either way, which the placing of a line in a window rests on.
A third has its own end (`@effective[2026-02-02,2026-03-01)`) and is replaced from
10 February: it pins that the server keeps the line's own end, so the briefing ends a
replaced line at the start of its replacement when that comes first. A decision of that
folder with its own end is replaced by a line that gives no date: the server gives that
line no effective range, and the briefing counts the decision as replaced all the same.

## Before: the Atlas home

The app opens on the Atlas. For this root it lists four vaults with their note counts. It
shows no line, no date, no sign of which vault or folder holds yesterday's correction, and
nothing about how much it read, and it has nothing to mark as seen or to come back to. A
person has to pick the vault, the folder and the note, and then compare stamps by eye. The
first four questions are unmet; `ui/src/briefing/baseline.test.tsx` pins that against the same
server answers. It opens the Atlas by its own address.

For briefing-5 the Briefing itself fell short until #695. It reported on one project, by the
day, and only decisions and replacements among its changes: no count of the night's lines,
notes, connections or contributors, and no view of all vaults at once. It was also not
reachable from the app.

For briefing-6 and briefing-7, `badce9a65` has the parts but no way to them: nothing in the
app opens the discovery panel or the private recap. The tests of both questions fail there,
because the briefing has no such button.

## After: the briefing

`ui/src/briefing/BriefingPage.test.tsx` has one test for each of the first four questions,
named after it, over the same answers. `home.test.tsx` runs the whole app with the briefing in
it, and follows an item into the real Inspector and Atlas and back.

briefing-5 needs agent writes, which this root does not have. Its test in
`ui/src/recap/morning/MorningRecap.test.tsx` runs over an invented night, and
`ui/e2e/briefing.e2e.ts` asks it of a real server and browser: two agents write through the
server into two vaults, and alice comes back ten hours later.

briefing-6 and briefing-7 run over the ferry of `ui/src/briefing/discover/fixture/root`, on
10 December 2026. `LookBack.test.tsx` and `home.test.tsx` ask them of captured answers, and
`ui/e2e/briefing.e2e.ts` of a real server and browser, with the way to the Atlas and back, a
preview that is discarded, and a vault that is taken away.

```sh
cd ui && npm test -- src/briefing src/recap  # a few seconds; no server, no network
npm run e2e -- briefing.e2e.ts               # builds and runs the real thing
```

## The captured answers

The tests do not type the server's answers by hand. `capture.py` copies `root/`, indexes
it, starts `exograph ui` as Alice and stores what the server answers (session, the graph
of each vault and of each folder, every note read `detailed`, the two review queues,
Activity) in `ui/src/briefing/fixture/harbor.json`.

```sh
cargo build --locked --bin exograph
python3 eval/briefing/capture.py --check     # exits 1 when the server answers otherwise
python3 eval/briefing/capture.py             # rewrites the capture
(cd ui && npx prettier --write src/briefing/fixture/harbor.json)
```

`--binary` names another build. CI does not run the capture; run `--check` when a change
touches the graph, read, review or activity answers.

## What it does not cover

- A browser run of the first four questions: their tests run in jsdom.
- The time of day. Write time is a day, in the server's time zone, so the window includes
  the whole day of the last visit and may show again what was read that day. On a hosted
  server, whose day may be behind the browser's, it starts one day earlier still. That
  rule is tested with a session in hosted mode, not with a server in another time zone. A
  server started with `exograph ui` is taken to share the browser's day.
- Drifted code anchors. The root has no code repository, so the review queue's drift
  items are tested with an item typed as the server words it (`<drift> <anchor>`, joined
  by `; `), not with a captured one.
- A second person. What one browser keeps is per identity, and tested with two identities,
  but the root has one person.
- Vaults of many hundred notes. The budgets and each kind of gap are tested with altered
  answers, not with a large root.
