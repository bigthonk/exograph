# Atlas film

A 25-second silent film of the Atlas, recorded from the real UI in 16:9 and 9:16. It goes
with the [decision film](../launch/README.md), which tells the same kind of story in stills.
Use it as a preview: the project, its people and its notes are invented, the assistant is a
script, and a line on every picture says so.

| Time | Scene | What the app does |
|---|---|---|
| 0:00 | Overview | Shows 18 notes in six groups. |
| 0:04 | New link | An assistant reads the launch date over MCP and links Help pages to it. The line grows on the map. |
| 0:09 | Focus | A press on Launch date brings the note and its neighbors out of the map. |
| 0:14 | Evidence | The Thursday line is marked superseded. Below it are the Friday line and the source it cites, opened. |
| 0:21 | Return | **All groups** goes back to the whole map, which has the new link. |

[story.json](story.json) holds the captions, times and names. [root/](root/) is the fixture.

## Record it

You need Node 22.18 or later and Rust. From the repository root:

```sh
(cd ui && npm ci && npm run build && npx playwright install chromium-headless-shell ffmpeg)
cargo build --locked --manifest-path rattle/rust/Cargo.toml -p exograph --bin exograph --features ui
node demo/atlas-film/record.mjs --binary rattle/rust/target/debug/exograph
```

The files go to `target/atlas-film/`, which Git ignores. Each run copies the fixture to a
temporary folder, starts its own local servers, and removes both at the end. It uses no
account, and fails if the page asks for anything outside its own server.

| Option | What it does |
|---|---|
| `--framing landscape` | Records one framing. `vertical` is the other. |
| `--fps 6` | Records a quick draft. The default is 30. |
| `--out DIR` | Writes somewhere else. |
| `--ffmpeg PATH` | Writes H.264 MP4 with your own FFmpeg, which needs libx264. Without it, Playwright's small FFmpeg writes VP9 WebM. |
| `--from DIR` | Films another `story.json` and `root/`. The five scenes and what happens in them stay the same. |

## What you get

| File | Size in pixels | About |
|---|---|---|
| `atlas-landscape.webm` | 1920 × 1080 | 4.8 MB |
| `atlas-vertical.webm` | 1080 × 1920 | 5.9 MB |
| `atlas-<framing>-1-overview.png` to `-5-return.png` | same as the film | 0.2 to 0.6 MB each |
| `atlas-<framing>-poster.png` | same as the film | 0.2 to 0.4 MB |
| `atlas-<framing>.md` | | Transcript with the stills |
| `atlas.vtt` | | The captions, for both framings |
| `film.json` | | Commit, binary, browser, and the size and SHA-256 of each file |

The vertical MP4 was 4.4 MB. Both WebM films took 3 minutes at 30 frames a second on a busy
64-core machine, and half a minute at 4.

**Reduced motion.** Offer `atlas-<framing>.md` with its stills instead of the film. It has
every caption and says what each picture shows. The stills come from a second run in which
the browser asks for reduced motion, so the app itself does not animate.

**Captions.** They are part of the picture. Add `atlas.vtt` as a track only where a player or
a screen reader needs the text, or viewers see each caption twice.

## Review it

`record.mjs` fails when a scene does not show what its caption says, a caption does not fit, or
the video has the wrong size or length or a sound track. When a scene fails, it also saves a
picture of the app then, `failed-<framing>.png`, or `failed-<framing>-still.png` for the stills. The rest needs eyes:

1. Play each film once at full size and once at the width of a phone, without sound. Read
   every caption before it changes.
2. In the second scene, watch the line grow from Help pages to Launch date.
3. In the fourth, read the Friday line and the source under it.
4. Look for cut-off words, an address bar, a real name, a path or a token. There should be none.
5. Read `atlas-<framing>.md` next to its stills. Each text should match its picture.
6. In `film.json`, check that `checkout.changed` is `false` and that the binary is the one you
   meant to show.

Keep the media out of the repository. Posting it is a separate decision.

## What is staged

- The clock. The page runs on a clock that moves one frame at a time, so motion has the
  app's own timing however slow the machine is. That clock stands while the index takes the
  assistant's link in, so the film does not show that wait.
- The camera. It crops and enlarges the app's picture. The round pointer is drawn on top.
- The window. In the vertical film it starts narrow and becomes wider when the third scene
  begins, so that the note opens beside the map.
- The fonts. They are the machine's own, so two machines give slightly different pictures.

## Test it

```sh
EXOGRAPH_BIN=$PWD/rattle/rust/target/debug/exograph node --test demo/atlas-film/film.test.mjs
```

This films the fixture in both framings at 4 frames a second, and checks that a story the app
does not show makes no film. Without `EXOGRAPH_BIN` it only checks the texts, the fixture and
the options. CI does not run these tests.
