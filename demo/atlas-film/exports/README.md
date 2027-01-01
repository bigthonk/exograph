# Kestrel launch teaser

**Atlas preview for review only.** The [media manifest](film.json) identifies the
clean build, browser, encoder, sizes and SHA-256 of the 17 assets in this take.
The [original Instagram draft](../../../docs/archive/launch-stories/drafts.md#instagram) is archived.

Before cleaning the build or removing the worktree, the owner should archive
the whole `target/atlas-review/` folder in durable private storage outside
the checkout. Reviewers should get that exact folder from the owner privately,
restore it under `target/` and check the hashes below. Keep the review record
with it. Never post this folder or commit it to Git.

Both cuts run 27 seconds at 30 fps with captions in the picture and no audio.
Use `atlas-vertical.mp4` upright and `atlas-landscape.mp4` in landscape.
Each has a `-poster.png` and a reduced-motion `.md` transcript with five stills.
Both share [atlas.vtt](atlas.vtt). Avoid displaying it over the burned-in captions.

**Poster alt text** — In the fictional Kestrel team’s Atlas, Launch plan sits
between Launch week and Release checklist. A line connects it to each note.

## Checks on this take

Each MP4 decoded to 810 frames. At simulated phone sizes (390 × 844
and 844 × 390, fit without cropping), the preview label and captions stayed
in frame. Look at 12 s for the two linked notes, 14.4 s for the crossed-out
Thursday, 16 s for Friday and 21 s for the open Rollout call. The focused
note names and source were readable in both simulations, though small
in landscape. Prefer the upright cut on phones. A real phone check is
pending. Preflight without a private word list returned 3 for 17 assets,
zero problems and 12 pending reviews.

## Repeat from the repository root

Use Linux, Git, Rust, Python 3, Node 22.18+ and FFmpeg with libx264 on PATH.
Start from the clean revision in `film.json` for the same inputs. This guide,
the manifest, committed VTT and tests were added after recording.
Move any earlier review folder aside.

```sh
(cd ui && npm ci && npx playwright install chromium-headless-shell)
CARGO_INCREMENTAL=0 CARGO_PROFILE_DEV_DEBUG=line-tables-only node demo/atlas-film/exports/cut.mjs
```

This builds the portable rewrite with the UI, seeds the [canonical sample](../../atlas-sample/README.md)
and checks it against `graph.json`. To show one link forming, the script holds
back the Launch week dependency on Launch plan in a disposable copy and drops
the seed index. The [recorder](../README.md) rebuilds it, then Relay reads the
plan and the Rollout call and restores the link through MCP. Relay is scripted.
The viewer is the fictional Alice. The UI, citations and graph changes are real.

Use the following checks from the checkout with the manifest. The first needs
no recordings. The second verifies the **original** review files byte for byte.
A new take has its own `film.json` and needs fresh review. Fonts, write dates
and encoder versions can change the bytes.

```sh
node --test demo/atlas-film/exports/cut.test.mjs
ATLAS_MEDIA=target/atlas-review/media node --test demo/atlas-film/exports/cut.test.mjs
```

## Before anyone clears this take

The [privacy preflight](../../../scripts/launch-privacy/README.md) checks metadata
and text. The recorder also checks framing, timing, the visible source and
local-only page requests. Neither grants approval. Run with the reviewer's
private word list outside the repository. Exit 3 means human review is pending.

```sh
python3 scripts/launch-privacy/preflight.py check demo/atlas-film/exports/privacy.json \
  target/atlas-review/media --private-words "$WORDS"
```

- [ ] Watch both cuts silently on a phone in their intended orientations. Read
  each caption before it changes. Check the preview and fictional labels,
  note names, source text, edges and player controls. Compare both transcripts,
  stills, posters and VTT.
- [ ] At 4 s follow Relay’s link, at 9 s open Launch plan, and at 13–23 s
  follow Thursday through Friday to Rollout call. Read Theo’s sentence about
  the second listing opening on Thursday evening and Alice’s choice of Friday.
  Check that the link remains on return.
- [ ] On a large screen follow the full privacy checklist above. Step through
  cuts, resizing and scrolls. Check frames, thumbnails and every still for
  names, tokens, paths, chrome, real activity and reflections. Inspect network
  traffic during capture in a fresh profile. Keep logs private.
- [ ] Only a person may complete the generated `review.json`. Repeat the check
  with `--review target/atlas-review/review.json` and require exit 0 and owner
  approval before any separate publication decision.
