# Starter task drafts

These are proposals. No issues have been filed for them here. Pick one
after the [quickstart](README.md). Check for existing work with a maintainer
before starting. Each draft has room for one contributor and can land alone.

## Documentation · Explain the launch replay IDs

- **Owner** — One docs contributor, [demo/README.md](../../demo/README.md) only.
- **Problem** — The offline demo prints `launch-3`. How can a reader trace it
  to Alice's decision without reading Rust?
- **Done when** — Add a short worked example matching `answer.current` to
  `events[].id` in the JSON output. Show the event that takes its place when
  the correction is left out. Make clear that Scout guessed and Alice gave no reason.
- **Check** — After [setup](README.md#run-the-launch-demo-from-source), run
  `cargo run --locked --offline --manifest-path rattle/rust/Cargo.toml -p exograph -- demo --json` with and without
  `--without-correction`. Expect `launch-3` and `launch-1` respectively.

## UX · Help a reader retry an empty search

- **Owner** — One UI contributor, [SearchPage.tsx](../../ui/src/search/SearchPage.tsx)
  and [its test](../../ui/src/search/SearchPage.test.tsx) only.
- **Problem** — A search for `zzzz` names the vaults searched but gives no
  suggestion for what to try next.
- **Done when** — Add a short hint to try fewer words or check filters.
  Preserve the query and vault list. Keep the hint out of the initial,
  loading and error states. Leave search logic and the API alone.
- **Check** — With Node 22.12+ in `ui/`, run `npm ci`, extend the existing
  no-hits test with the fake client, then run `npm test -- src/search/SearchPage.test.tsx`
  before and after the copy change. Include the two messages in the PR.

## Tests · Show that replayed answers are independent

- **Owner** — One Python contributor, [test_current_answer.py](../../examples/current-answer/test_current_answer.py) only.
- **Problem** — Could a caller editing a recorded answer accidentally change
  the next reader's result?
- **Done when** — Use one [Replay](../../examples/current-answer/tool_client.py)
  instance. Make the [client's](client.py) detailed `read` of line 13, change
  the returned author's actor in memory, then repeat the same call. Check
  that the second actor is still `person:bob`. Leave the recording untouched.
- **Check** — Run `python3 examples/current-answer/test_current_answer.py`
  offline. The new test should pass on the existing implementation.

## Maintainer checklist and starter issue template

Before offering a task, repeat the [quickstart](README.md) in a clean checkout.
Compare the two client outputs and check the demo and test results. Copy one
draft into the template below as a dry run. Replace relative file links with
full GitHub URLs before copying to an issue. Verify the links, reproduce the
starting point and confirm its acceptance check works independently.
Record the revision, results and any gaps on the coordinating PR. Check for
overlap with open work and agree on a contributor and reviewer before assigning.
This template stays in docs, separate from the [draft bug and feature forms](../launch/github/README.md).

```markdown
## Title and problem
What does the reader or developer get stuck on? Give a public or invented example.

## Ownership
Contributor, reviewer, files in scope, exclusions, related work.

## Reproduce and verify
Starting revision, prerequisites, exact commands, current result and expected result.
For new behaviour, link the failing evaluation first. For a fix, give the failing test.

## Done when
List the observable result and the evidence to include in the PR.

## First review
PR link | Ready (UTC) | First review link and time (UTC) | Elapsed hours
```

Keep the last line with the task, or in its PR description for a draft. Start
at PR creation, or the first “ready for review” event for a draft PR. Use the
first substantive human review or actionable maintainer comment after that
point. Exclude self-reviews, bots and CI. Mark it **pending** until then,
then subtract the two timestamps in calendar hours, including weekends.
For example, 09:30 to 11:00 UTC on the same day is 1.5 hours.
