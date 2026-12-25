# A private recap and a public picture of it (#700)

**recap-1.** What mattered in my memory this week, and this year? Which lines does each claim
rest on, and what was not covered?

**recap-2.** Can I show others how the memory grew in that time, and see exactly what they will
get before anything is saved?

**recap-3.** Can they learn a title, a path, a date, an author, the shape of my graph or the
existence of a vault I cannot read from the file, its name, its metadata or its description?

**recap-4.** My access to a vault ends while I look at the preview. Can I still save it?

The memory is invented (`ui/src/recap/review/testing.ts`). It has four vaults, one of them out of
reach and one too small to count. Every title and path holds a planted name, and some hold markup,
addresses or hidden characters.

```sh
cd ui && npm ci && npx playwright install chromium-headless-shell
npm test -- src/recap/review src/sharing/export
```

It needs no server, key or network, and calls no model.

Before: on `3005018be` nothing joins the period review, the milestones, the boundary and the
renderers. The tests fail to import `recap/review` and `sharing/export`, and a person has no way
from one to the other.

After: `RecapReview.test.tsx` covers the first question and `SharePanel.test.tsx` the second and the
fourth. `check.mjs`, run by `browser.test.mjs`, saves the six files with the real renderers in
Chromium for the third, and repeats the fourth there. The answer to the fourth is no: the file is
thrown away.

Not covered: what a size band, or several exports side by side, tell somebody who knows the
project. `ui/src/sharing/privacy/README.md` says what stays at risk.
