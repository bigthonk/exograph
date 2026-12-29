# The other source behind ten copies (#885)

**search-origins-1.** Ten notes copied one decision from the minutes of a meeting, and a survey
contradicts it. When I search for it, do I see on the first page that the ten have one source,
and which other sources speak of it?

**search-origins-2.** Two desks wrote down the same sentence, each from a letter of its own. Are
they still two sources?

**search-origins-3.** One line cites a plan that I cannot open. Does Search say so, instead of
that nothing is cited, and does it join the line to no other?

The memory is invented: `ui/e2e/search-origins.e2e.ts` writes it, and the unit tests hold the
same case in `ui/src/search/testing.ts`.

Run `cd ui && npx vitest run src/search`, which needs no server, network or key, and
`npm run e2e -- search-origins.e2e.ts` for the real server in a browser.

Before: on `c42d6ea9d` there is no **Group by origin**, and the ten copies are hits 1 to 10. After: they
are one row, and the survey is named under it. The journey prints how many recorded origins are
in sight at 1440 by 900 and 390 by 844, by rank and grouped.
