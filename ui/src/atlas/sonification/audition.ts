import { createGraphSound, type GraphSoundKind } from './index';

const sound = createGraphSound();
const cues = document.querySelector<HTMLFieldSetElement>('#cues');
const burst = document.querySelector<HTMLButtonElement>('#burst');
const status = document.querySelector('output');
const volume = document.querySelector<HTMLInputElement>('#volume');
const mute = document.querySelector<HTMLInputElement>('#mute');
const quiet = document.querySelector<HTMLInputElement>('#quiet');
const layers = document.querySelector<HTMLInputElement>('#layers');

function configure() {
  sound.configure({
    volume: (volume?.valueAsNumber ?? 0) / 100,
    muted: !!mute?.checked,
    quiet: !!quiet?.checked,
    layers: !!layers?.checked,
  });
}

document.addEventListener('input', configure);
document.querySelector<HTMLButtonElement>('#enable')?.addEventListener('click', (event) => {
  configure();
  void sound.unlock(event).then((ready) => {
    if (status) status.value = ready ? 'Ready' : 'Sound off. Try enabling again.';
    if (cues) cues.disabled = !ready;
    if (burst) burst.disabled = !ready;
  });
});
document.querySelector('#stop')?.addEventListener('click', sound.stop);

function cue(kind: GraphSoundKind, label: string) {
  const button = document.createElement('button');
  button.textContent = label;
  button.addEventListener('click', () => sound.play({ kind, replayed: false }));
  cues?.append(button);
}
cue('note', 'New note');
cue('observation', 'Appended observation');
cue('link', 'Link');
cue('reinforcement', 'Reinforcement');
cue('discovery', 'Discovery');
cue('resolution', 'Resolved contradiction');

burst?.addEventListener('click', () => {
  for (let i = 0; i < 100; i++) sound.play({ kind: 'link', replayed: false });
});
window.addEventListener('pagehide', (event) => {
  if (!event.persisted) sound.teardown();
});
