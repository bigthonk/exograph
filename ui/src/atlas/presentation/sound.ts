import type { DisplaySound } from '../display';
import { createGraphSound, type GraphSoundKind, type SoundPreferences } from '../sonification';

// A read is not a reinforcement and an append need not resolve a conflict.
// Sound only the three kinds the live trace can identify on the loaded map.
const cues: Partial<Record<Parameters<DisplaySound['play']>[0], GraphSoundKind>> = {
  write: 'observation',
  hit: 'discovery',
  traverse: 'link',
};

export function graphAudio(preferences: SoundPreferences) {
  let audio: ReturnType<typeof createGraphSound> | null = null;
  function stop() {
    audio?.teardown();
    audio = null;
  }
  const sound: DisplaySound = {
    async start(event) {
      stop();
      if (!event) throw new Error('Sound needs a click.');
      const instance = createGraphSound(preferences);
      audio = instance;
      const unlocked = await instance.unlock(event);
      if (audio === instance && !unlocked) {
        stop();
        throw new Error('Sound unavailable.');
      }
    },
    play(kind) {
      const cue = cues[kind];
      if (cue) audio?.play({ kind: cue, replayed: false });
    },
    stop,
  };
  return {
    sound,
    configure(next: Partial<SoundPreferences>) {
      Object.assign(preferences, next);
      audio?.configure(next);
    },
  };
}
