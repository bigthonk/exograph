import type { LiveEventMeta } from '../../live/bus';

// One soft sine pluck per cue. Pitch, glide and decay distinguish the events.
// The last two linger a little longer so a discovery or resolution stands out.
type Pluck = readonly [startHz: number, endHz: number, seconds: number];
const palette = {
  note: [392, 392, 0.24],
  observation: [330, 294, 0.13],
  link: [440, 554, 0.17],
  reinforcement: [247, 247, 0.29],
  discovery: [523, 784, 0.34],
  resolution: [587, 392, 0.38],
} satisfies Record<string, Pluck>;

export type GraphSoundKind = keyof typeof palette;
export interface GraphSoundEvent extends LiveEventMeta {
  kind: GraphSoundKind;
}

export interface SoundPreferences {
  muted: boolean;
  volume: number;
  quiet: boolean;
  layers: boolean;
}

function clamp(volume: number) {
  return Number.isFinite(volume) ? Math.max(0, Math.min(1, volume)) : 0;
}

/** One instance per mounted viewer. Only unlock opens an audio device. */
export function createGraphSound(preferences: Partial<SoundPreferences> = {}) {
  const settings = { muted: false, quiet: false, layers: false, volume: 0.5, ...preferences };
  let context: AudioContext | undefined;
  let master: GainNode | undefined;
  let unlocked = false;
  let disposed = false;
  const voices = new Set<() => void>();
  let stopLayer: (() => void) | undefined;
  let timer: number | undefined;
  let leading: GraphSoundKind | undefined;
  let count = 0;
  let nextLayer = 0;

  function stop() {
    window.clearTimeout(timer);
    timer = undefined;
    leading = undefined;
    count = 0;
    for (const cancel of voices) cancel();
  }

  function visibilityChanged() {
    if (document.hidden) stop();
  }

  function close() {
    stop();
    unlocked = false;
    nextLayer = 0;
    if (context) {
      document.removeEventListener('visibilitychange', visibilityChanged);
      context.onstatechange = null;
      void context.close().catch(() => undefined);
      context = undefined;
      master = undefined;
    }
  }

  function configure(changes: Partial<SoundPreferences>) {
    Object.assign(settings, changes);
    settings.volume = clamp(settings.volume);
    if (settings.muted || !settings.volume) stop();
    else if (settings.quiet || !settings.layers) stopLayer?.();
    if (master && context) {
      const level = settings.volume * (settings.quiet ? 0.25 : 1);
      // Smooth slider changes during a cue. With no voices there is no step to hear.
      if (voices.size) master.gain.setTargetAtTime(level, context.currentTime, 0.005);
      else master.gain.setValueAtTime(level, context.currentTime);
    }
  }

  /** Call synchronously from a button click, including keyboard activation. */
  async function unlock(event: MouseEvent) {
    if (
      disposed ||
      !event.isTrusted ||
      event.type !== 'click' ||
      event.eventPhase === Event.NONE ||
      document.hidden
    )
      return false;
    let audio = context;
    try {
      if (!audio) {
        audio = new AudioContext();
        context = audio;
        master = audio.createGain();
        master.connect(audio.destination);
        configure({});
        audio.onstatechange = () => {
          if (context?.state !== 'running') stop();
        };
        document.addEventListener('visibilitychange', visibilityChanged);
      }
      if (audio.state !== 'running') await audio.resume();
      if (audio !== context) return false; // Unmounted or replaced while resuming.
      unlocked = audio.state === 'running' && !document.hidden;
      return unlocked;
    } catch {
      if (audio === context) close();
      return false;
    }
  }

  function pluck(audio: AudioContext, output: GainNode, [from, to, duration]: Pluck, peak: number) {
    // Give the audio thread a little lead time to preserve the soft attack.
    const start = audio.currentTime + 0.01;
    const end = start + duration;
    const voice = audio.createOscillator();
    const envelope = audio.createGain();
    voice.frequency.setValueAtTime(from, start);
    voice.frequency.exponentialRampToValueAtTime(to, start + duration * 0.45);
    envelope.gain.setValueAtTime(0, start);
    envelope.gain.linearRampToValueAtTime(peak, start + 0.012);
    envelope.gain.exponentialRampToValueAtTime(0.0001, end - 0.01);
    envelope.gain.linearRampToValueAtTime(0, end);
    voice.connect(envelope);
    envelope.connect(output);
    const release = () => {
      voice.onended = null;
      voice.disconnect();
      envelope.disconnect();
      voices.delete(cancel);
      if (stopLayer === cancel) stopLayer = undefined;
    };
    const cancel = () => {
      voice.stop();
      release();
    };
    voice.onended = release;
    voice.start(start);
    voices.add(cancel);
    voice.stop(end);
    return cancel;
  }

  function audible() {
    return (
      unlocked &&
      context?.state === 'running' &&
      !document.hidden &&
      !settings.muted &&
      settings.volume > 0
    );
  }

  function flush() {
    const kind = leading;
    const busy = count >= 4;
    timer = undefined;
    leading = undefined;
    count = 0;
    if (!kind || !audible() || !context || !master) return;
    if (voices.size >= 3) stopLayer?.();
    if (voices.size >= 3) return;
    pluck(context, master, palette[kind], 0.04);
    if (
      busy &&
      settings.layers &&
      !settings.quiet &&
      context.currentTime >= nextLayer &&
      voices.size < 3
    ) {
      stopLayer = pluck(context, master, [196, 196, 0.38], 0.012);
      nextLayer = context.currentTime + 2;
    }
  }

  function play({ kind, replayed }: GraphSoundEvent) {
    if (replayed || !audible()) return;
    // A fixed window, even for a continuous stream. Longer cues take precedence.
    if (!leading || palette[kind][2] > palette[leading][2]) leading = kind;
    count++;
    timer ??= window.setTimeout(flush, 100);
  }

  function teardown() {
    disposed = true;
    close();
  }

  return { unlock, play, configure, stop, teardown };
}
