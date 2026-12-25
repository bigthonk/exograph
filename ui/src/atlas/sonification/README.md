# Atlas graph sounds

Can a listener distinguish a resolved contradiction from a routine append, even when
100 changes arrive together, without hearing the same change again on replay?
The related `open-conflict` question in
[`eval/compare/orggen3.py`](../../../../eval/compare/orggen3.py) asks whether a
claim is settled. A settled claim might never have had a contradiction.
The caller must establish that a conflict was resolved before sending that cue.

## Try it

From `ui/`, run `npm ci` and `npm run dev`, then open
`/src/atlas/sonification/audition.html` on the dev server. No account or vault is
needed. Tab to **Enable sound**, press Enter, and compare the six buttons. Try
**Send 100 events** with layering off, then on. Mute or set the volume to zero
for silence. The page uses synthetic events and has no motion.

Run `npm test -- src/atlas/sonification` for the fake-clock checks. They check
pitch contours, levels and scheduling. Judging audibility on speakers still takes
a listener.

## Use it

Create one instance per viewer on mount. Pass only changes the viewer may see.
Use the live bus's `replayed` flag. Replays are always silent. Feed each change
once, through a single adapter, including when replacing an older chime.

```ts
import { createGraphSound, type GraphSoundEvent } from './sonification';

const sound = createGraphSound({ volume: 0.4 });
enableButton.onclick = (event) => {
  void sound.unlock(event); // In React pass event.nativeEvent. On false, offer another try.
};

// For example, an append sends { kind: 'observation', replayed: false }.
function onChange(event: GraphSoundEvent) {
  sound.play(event);
}
muteButton.onclick = () => sound.configure({ muted: true });
stopButton.onclick = sound.stop; // Drop pending events and cut current voices.
// On unmount or viewer change, unsubscribe onChange and call sound.teardown().
```

`note` is a new note, `observation` an append and `resolution` a resolved
contradiction. The other cues are `link`, `reinforcement` and `discovery`.
Until unlock succeeds, events are dropped. Hiding the document cancels playback.
The owner supplies preferences. Nothing is stored or sent, and volume (0–1)
controls only this instance.

Each 100 ms batch selects its longest cue. A low layer yields its slot if
needed. When three event cues are already playing, the batch is dropped.
Four or more events can add one soft low tone every two seconds when `layers`
is enabled. Quiet mode skips this layer and quarters the gain.
