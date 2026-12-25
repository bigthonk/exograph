# Try the two Atlas entry points

**Evaluation question (#372)**

Starting with Thursday, can a new reader find the replacement, identify who made
it, verify the source and tell which work depends on the decision without losing
their place? This exercises the supersession and provenance questions from
`eval/compare/orggen3.py` in the UI.

On `58a25c57b` the Atlas lists the old line but has no decision focus region.
The two fixture paths fall through to the ordinary Atlas. Run the regression
checks from `ui/` with
`npm test -- src/atlas/decision.e2e.test.tsx src/atlas/atlas-links.e2e.test.tsx src/atlas/edges.test.ts`.

## Develop

Start the UI as described in `ui/README.md`, sign in to a disposable root and
open `/atlas/fixture/map` or `/atlas/fixture/list`. Both use the same synthetic
launch from #365 with the sources and dependencies from #371 and an example
code anchor. They make no Atlas requests. The shell still needs a session.
The two links keep the selected line and open source. The production Atlas
retains its existing address and scrubber.

Import `DecisionFocus` from `./DecisionFocus`. It takes the selection, visible
lines, related graph edges, the current time filter and an overview callback.
Pass `startOf` on both live and historical maps to look up the dates of
replacements in the original read. For history, also pass `asOf` for links
and `lineDay` for the resolved UTC day. Set
`partial` to `vault` if the selection's vault is incomplete, or `other-vaults`
if only other vaults are incomplete. The graph can return links to other
readable vaults (see `src/mcp/api/graph.rs`).
For an isolated render, pass `sample` with `sources`, `source` and `onSource`.
In the live Atlas, navigate the observation list with Home, End or the arrows.
A replacement comes from the selected line's `superseded_by`. A relation
describes the note, and does not establish why a decision changed.

## Compare before choosing

Use five new participants. Alternate which design is first. Start each task
set on the bare fixture path with no selection. Give each participant the
same prompts in both designs, without showing the expected answers.

1. You remember a Thursday launch. What is the plan now, and who changed it?
2. Open the evidence for the change. Did anyone confirm the reason?
3. Which work depends on this decision? Find the code it references.
4. Return to the overview. Find the statement you started with again.

For each participant and design, record the order, task success without help,
wrong answers, time to the evidence, whether they lost their place and any
keyboard or motion barriers. Use anonymous participant numbers. Check for
Friday stated by Alice, the Release check, Scout's unconfirmed inference,
the launch announcement, support rota and `launch.ts`. Compare first attempts
separately because a reader can remember answers in the second design.
Report individual results for the three people who saw one design first and
the two who saw the other first before choosing an entry point.
No participant results are recorded here.
