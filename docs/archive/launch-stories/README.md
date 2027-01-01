# Two weeks of founder stories

> Historical record. For current guidance, see [Contributing](../../../CONTRIBUTING.md) and the [architecture](../../ARCHITECTURE.md).

Drafts for the owner to review. Day 1 is the first editorial slot. Nothing here
schedules a post, contacts a reader or authorizes publication. If a check fails,
hold that piece. The article can go ahead independently.

| When | Piece | Audience | One action | Release dependency |
| --- | --- | --- | --- | --- |
| Week 1 · Day 1 | **Reserved** for the [independent Rattle field report (#747)](https://github.com/bigthonk/exograph/issues/747) and its own excerpts | Systems engineers | Inspect the vault listing example | None. Leave the first technical slot open until its author is ready. |
| Week 1 · Day 3 | [Instagram · Atlas](drafts.md#instagram) | Friends who use several assistants | Follow the date in the clip | Preview only. Hold for approved footage. |
| Week 1 · Day 5 | [LinkedIn · The handoff](drafts.md#linkedin) | Project leads handing work between assistants | Try the browser replay | None. Check the live replay first. |
| Week 2 · Day 9 | [X · Building with agents](drafts.md#x) | Engineers reviewing agent-written code | Inspect one review round | None. Check the public record first. |
| Week 2 · Day 12 | [Show HN · Run both cases](drafts.md#show-hn) | Developers evaluating local memory tools | Run the paired demo | **Hold for a fresh release.** |
| Week 2 · Day 14 | Owner review | Founder | Pick one confusing step to reproduce with fictional data | No post. |

Each block quote is copy. Keep the production notes and optional follow-up
questions separate. Use a follow-up only in a later discussion, one at a time.
Ask for invented examples, never transcripts, sign-in links or contact details.
Have the founder confirm all first-person statements, including how they use
the LinkedIn example. Check the Instagram and Show HN introductions against
[the opening of the essay](../../WHY.md).

## Source checks before use

- **Instagram.** Check the map against [Atlas M2](../../ui/ACCEPTANCE.md). Fill the placeholder
  from the [film manifest (#765)](https://github.com/bigthonk/exograph/issues/765)
  only after owner and [privacy review (#757)](https://github.com/bigthonk/exograph/issues/757).
  Match the revision, hash and fictional Kestrel labels to the approved cut.
  Check the captions with sound off on a phone and rewrite the alt text for
  the final frame. Keep the preview label visible. No real workspace captures.
- **LinkedIn.** Walk through [the browser sample](../../../site/demo/README.md)
  using [the replay events](../../../demo/memory/replay-v1.json). Choose **Move
  launch to Friday**, then **Switch reader** and open **Inspect evidence**.
  Switching first leaves Relay on Thursday. The checklist supports only the pending review.
  This replay is separate from the Kestrel film. Use an optional still only
  after the same owner and privacy checks as the reel.
- **X.** Compare [the public excerpts](../../../site/experience/record.json)
  with [round 47 of PR #497](https://github.com/bigthonk/exograph/pull/497),
  [the fix](https://github.com/bigthonk/exograph/commit/035f178e0b91f4c6bc33305910c8c5f959c9f254)
  and [the essay correction](https://github.com/bigthonk/exograph/commit/f47ab336bc52090a0a9853b0dd2b0bc744f8cd0c).
  The essay retells the agents’ exchange. Who caught the mistake is unknown.
- **Show HN.** v0.1.0 lacks the demo. Wait for a public stable release built
  from the portable rewrite and the owner’s [go decision for each platform](https://github.com/bigthonk/exograph/issues/768).
  On both macOS and Linux, use the draft’s link in a browser, match the
  downloaded archive to its published checksum and release tag, unpack
  into a clean directory and repeat both commands in
  [the draft](drafts.md#show-hn). Hold on any mismatch. Check the historical
  numbers and scope against [the comparison](../../BENCHMARKS.md) and the
  [run notes](../../../eval/compare/results/2026-12-18/README.md).
  A local build cannot clear the download check.

## Check locally

From the repository root with Git, Python 3.9+ and the pinned Rust toolchain.
After the build, these checks use only local fixtures and stored answers.

```sh
cargo build --locked --manifest-path Cargo.toml -p exograph --bin exograph
python3 docs/archive/launch-stories/test_stories.py
python3 eval/compare/report.py eval/compare/results/2026-12-18 --check
python3 eval/compare/gate.py eval/compare/results/2026-12-18
```

Expect Friday with Thursday in history, then Thursday alone. Both runs leave
Scout’s reason unconfirmed. The stored scores should reproduce, with an input
token ratio of 2.93. No model, account or personal notes are needed.
