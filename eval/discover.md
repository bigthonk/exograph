# An older line that bears on today's work (#699)

**discover-1.** This week I wrote down when the last winter sailing leaves. Is there something
older in the project that bears on it? Why, how long ago is it from, and what do the two
share?

**discover-2.** Is no connection suggested when the best link is only a source that everybody
cites, or when the older line was replaced, is disputed, is left out or may not be read any
more? The daily memory may then offer a line of its own, and if it has none either the panel
says nothing.

**discover-3.** Which of our open questions has a later line that speaks to it, and is that
line disputed?

The root is `ui/src/briefing/discover/fixture/root`, an invented ferry. On 8 December 2026
the last winter sailing was set to leave the east quay at 18:30, from a tide survey. In
March 2025 a line of another folder, from the same survey, had ruled out waiting at that
quay around low water. Three other notes share only the crew handbook with it. Two questions
of April have a later line that names them, and one of those lines is disputed.

Run `cd ui && npx vitest run src/briefing/discover`. It needs no server, network or key: the
answers were captured from a real server (`fixture/capture.py` beside the root).

Before: on `c2983713e` the briefing lists the new sailing and not the line on low water. The
first test of `example/Example.test.tsx` pins that. After: the second test finds that line in
the panel, with the 644 days between the two and the survey they share. `connection.test.ts`
and `DiscoverPanel.test.tsx` cover the second question, `followups.test.ts` the third. The
briefing mounts the panel (briefing-6 in `briefing/README.md`).
