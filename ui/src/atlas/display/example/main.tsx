// The example's own page, for trying the display without a server. The app never loads it.
//
//   npm run dev, then http://localhost:5173/src/atlas/display/example/
//
// `window.ambientExample` drops, restores and ends the invented connection, and
// check.mjs uses it.

import '../../../styles.css';

import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';

import { applyStoredPreferences } from '../../../theme/initial';
import type { DisplaySound } from '..';
import { Example } from './Example';
import { syntheticSource } from './synthetic';

applyStoredPreferences();

/** One soft sine for each call. The app would pass its own sound palette here. */
function chime(): DisplaySound {
  let audio: AudioContext | null = null;
  return {
    start: async () => {
      audio ??= new AudioContext();
      await audio.resume();
    },
    play: () => {
      if (!audio) return;
      const tone = audio.createOscillator();
      const level = audio.createGain();
      tone.frequency.value = 523;
      level.gain.setValueAtTime(0.03, audio.currentTime);
      level.gain.exponentialRampToValueAtTime(0.0001, audio.currentTime + 0.6);
      tone.connect(level).connect(audio.destination);
      tone.start();
      tone.stop(audio.currentTime + 0.6);
    },
    stop: () => {
      void audio?.close();
      audio = null;
    },
  };
}

const example = syntheticSource('person:alex');
const other = syntheticSource('person:blair');
const sources = [example.source, other.source];
const sound = chime();

declare global {
  interface Window {
    ambientExample?: ReturnType<typeof syntheticSource>;
    ambientOther?: ReturnType<typeof syntheticSource>;
  }
}
window.ambientExample = example;
window.ambientOther = other;

const root = document.getElementById('root');
if (!root) throw new Error('index.html has no #root');
createRoot(root).render(
  <StrictMode>
    <Example sources={sources} sound={sound} />
  </StrictMode>,
);
