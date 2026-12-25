# Ambient display for a second monitor

A fullscreen surface that keeps a graph on a spare screen during a work session (issue
694). It opens with an anonymous illustration. The person's own graph appears only when
they ask for it. In Atlas, choose **Display and sound** and then **Open display**.

## Use it

```tsx
import { AmbientDisplay, activityFromPulse, frameFromScene, type PrivateSource } from './display';

// Keep it in a useMemo. Handing it over reads nothing: `open` runs when the person
// chooses "Show my graph", and again each time they do.
const source: PrivateSource = {
  viewer: session.caller.actor,
  open: (sink, signal) => {
    sink.frame(frameFromScene(scene, (note) => passes(filters, note, null)));
    const stopCalls = subscribeLiveEvents((event, meta) => {
      const pulse = meta.replayed ? null : pulseFor(event);
      const activity = pulse && activityFromPulse(pulse);
      if (activity) sink.activity(activity);
    });
    // `onStreamStatus` stands for what the mounting code has to supply: see below.
    const stopStatus = onStreamStatus(sink.status);
    const stop = () => {
      stopCalls();
      stopStatus();
    };
    // A status of `denied` that came at once has already ended this view.
    if (signal.aborted) stop();
    else signal.addEventListener('abort', stop);
  },
};

// The parent takes the display away when `onExit` is called.
<AmbientDisplay privateSource={source} onExit={close} />;
```

- `sink.status` needs the live stream's own status: `connecting`, `live`, `lost` and
  `denied`. The live bus (`subscribeLiveEvents`) carries calls. The Atlas adapter in
  [presentation/feed.ts](../presentation/feed.ts) reads connection status from
  [presentation/stream.ts](../presentation/stream.ts), published by `useLiveTrace`.
- `sink.frame` replaces the whole picture. Send a new one when the graph changes, and
  send it before the activity on a new note.
- `privateSource={null}` when nobody is signed in: then there is no private view.
- `sound` takes a `DisplaySound`. Its `start` receives the native button click to unlock audio.
- Atlas sets `privateSource.loadedOnly` to label the subset of loaded notes matching filters.
  It omits the source on an empty map or a past day.
- For a confirmed public size band, Atlas passes the [public model](../../sharing/privacy/README.md)
  as `ring` and leaves out the private source. The ring is static and has no download button.
- `renderWallpaper({ width, height })` gives the illustration as a PNG.

The example needs no server and holds only invented data:

```sh
cd ui && npm ci && npm run dev
# then open http://localhost:5173/src/atlas/display/example/
```

`window.ambientExample` there has `lose()`, `recover()` and `deny()` for the connection, and
the event `example:next-viewer` on `window` signs somebody else in.

## What it does

| When                                 | Then                                                                                       |
| ------------------------------------ | ------------------------------------------------------------------------------------------ |
| It opens                             | The illustration, labelled "Illustration, not your graph". No sound                        |
| "Show my graph"                      | The source is opened. The label counts the notes and names none                            |
| The window loses the focus           | The graph is replaced by the illustration in the same task, and the source is closed       |
| The tab is hidden                    | The same, and no frame or timer runs until it is back                                      |
| Cover, or `c`                        | A blank screen, over a closed private view. Escape leaves full screen but does not lift it |
| `denied`, sign-out or another viewer | The graph is replaced by the illustration, and the label says why                          |
| `lost`                               | The last picture stays, marked "disconnected, as of" its time, until the source reports in |
| Pause, or `p`                        | Nothing moves, and sound goes off. The newest frame shows on Resume                        |
| Full screen, or `f`                  | If the browser refuses, a line says so and the display still fills the window              |
| Escape                               | Leaves full screen; a second Escape closes the display                                     |
| Reduced motion                       | The illustration is still. A call takes a still outline for two seconds                    |
| Nobody moves for four seconds        | The controls and the pointer go, unless a control has the keyboard's focus                 |

The keys follow the "Character key shortcuts" setting. After anything hides the graph, it
comes back only through "Show my graph".

**The private view needs the focus.** Working in another window hides it, so what stays on
the second monitor meanwhile is the illustration. That is what the issue asks for, and it
is the main limit of the private view as an ambient one.

## What stays private

- A frame has positions, sizes and links, and no field for a title, path, author or date.
  Ids match links and calls to dots. From the Atlas they are a vault and a path, so they
  are private too. They are never drawn, spoken or saved.
- A call shows only on notes the frame has, and runs only along links it has. Any other is
  dropped in silence, so nothing hints at a note the viewer cannot read.
- The illustration is made from constants, and the wallpaper from the illustration.
  Neither takes a graph. The public size ring uses the export boundary from issue 691.
  A real graph cannot be saved here.
- The display makes no request and stores nothing.

The limits of that:

- The shape and size of a graph can identify a project even without names. The private
  view shows both to anyone who can see the screen.
- The page cannot stop screenshots, screen sharing or recording, and it cannot see who is
  in the room. A window that shares its screen while it keeps the focus stays visible.
- While a stream is lost, the last picture stays. A permission withdrawn meanwhile takes
  effect when the source next says `denied`.
- It does not keep the screen awake, and does not guard against burn-in.

## What it costs

At most 2,000 notes and 8,000 links are drawn, and at most the first 10,000 and 40,000 of a
frame are read. The label says when notes are left out. It does not say so of links. A
canvas holds at most as many pixels as a 4K screen. At most three calls a second show, and
the rest of a burst is dropped. Pulses are drawn 20 times a second. Without one, nothing is
painted.

One run of `check.mjs`, 40 seconds a row, at 1920 by 1080 in headless Chromium on a shared
Linux server without a GPU:

| Left alone                              | Frames a second | Main thread | Heap after a collection |
| --------------------------------------- | --------------- | ----------- | ----------------------- |
| Illustration, a pulse each 6 s          | 6.6             | 2.3%        | +103 KiB                |
| Private, 260 notes and a call each 2.5s | 15.0            | 4.9%        | +109 KiB                |
| Hidden                                  | 0               | 0.09%       | 0 KiB                   |
| Reduced motion                          | 0               | 0.02%       | +59 KiB                 |

## Check it

```sh
cd ui
npx vitest run src/atlas/display
npx playwright install chromium-headless-shell
node src/atlas/display/example/check.mjs                       # about a minute
node src/atlas/display/example/check.mjs --seconds 600         # a longer session
```

The unit tests run eight hours on a fake clock. `check.mjs` measures the table above and
tries full screen granted and refused, the wallpaper file, 60 reopenings and the network in
a real browser. A headless page is never really hidden and never loses the focus, so the
script sends the page the events a browser would. Not tried: a physical second monitor, a
GPU, Firefox and Safari, and whether some system takes the focus away for a moment while a
window goes full screen. If one does, the private view closes and has to be asked for again.

## A native screensaver

Not built, and nothing is installed. This is an assessment from general knowledge of the
platforms, not from a prototype.

| System  | What it would take                                                                                                                          |
| ------- | ------------------------------------------------------------------------------------------------------------------------------------------- |
| macOS   | A `.saver` bundle with a `ScreenSaverView`, signed and notarized, run by the system in a sandbox. The drawing would be ported or web-hosted |
| Windows | A `.scr` file, which is a program that answers `/s`, `/p` and `/c`, signed to avoid warnings                                                |
| Linux   | A program for XScreenSaver. GNOME and most Wayland lockers run none                                                                         |

The illustration could be ported: it is a few constants and two paths. The private view
should not be:

- A screensaver runs because the person has gone, often over a locked screen. That is when
  this display hides the graph.
- It has no focus to lose, so the rule that protects the private view has nothing to act on.
- It would need a credential outside the browser tab, where the inspector's token lives now,
  and a process that reads the memory while nobody is there.

A native one should therefore show the illustration alone and hold no credential.
