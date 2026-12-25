import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { createGraphSound, type GraphSoundKind } from './index';

function trustedClick(eventPhase: number) {
  return { type: 'click', isTrusted: true, eventPhase } as MouseEvent;
}
const click = trustedClick(Event.AT_TARGET);

function parameter() {
  return {
    setValueAtTime: vi.fn<(value: number, at: number) => void>(),
    setTargetAtTime: vi.fn<(value: number, at: number, timeConstant: number) => void>(),
    linearRampToValueAtTime: vi.fn<(value: number, at: number) => void>(),
    exponentialRampToValueAtTime: vi.fn<(value: number, at: number) => void>(),
  };
}

function oscillator() {
  return {
    frequency: parameter(),
    start: vi.fn(),
    stop: vi.fn(),
    connect: vi.fn(),
    disconnect: vi.fn(),
    onended: null as (() => void) | null,
  };
}

function gain() {
  return { gain: parameter(), connect: vi.fn(), disconnect: vi.fn() };
}

class FakeAudio {
  currentTime = 10;
  state: AudioContextState = 'running';
  destination = {};
  resume = vi.fn(() => Promise.resolve());
  close = vi.fn(() => Promise.resolve());
  lastGain!: ReturnType<typeof gain>;
  firstVoice?: ReturnType<typeof oscillator>;
  lastVoice!: ReturnType<typeof oscillator>;
  createGain() {
    this.lastGain = gain();
    return this.lastGain;
  }
  createOscillator = vi.fn(() => {
    this.lastVoice = oscillator();
    this.firstVoice ??= this.lastVoice;
    return this.lastVoice;
  });
  onstatechange: (() => void) | null = null;
}

let audio: FakeAudio;
let sound: ReturnType<typeof createGraphSound>;
const open = vi.fn(function () {
  return audio;
});

beforeEach(() => {
  vi.useFakeTimers();
  audio = new FakeAudio();
  open.mockClear();
  vi.stubGlobal('AudioContext', open);
  sound = createGraphSound();
});

afterEach(() => {
  sound.teardown();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

function send(kind: GraphSoundKind = 'note', count = 1) {
  for (let i = 0; i < count; i++) sound.play({ kind, replayed: false });
}

function flush() {
  audio.currentTime += 0.1;
  vi.advanceTimersByTime(100);
}

it('drops events until a user activates the sound button, with no backlog', async () => {
  send();
  expect(await sound.unlock(new MouseEvent('click'))).toBe(false);
  expect(await sound.unlock(trustedClick(Event.NONE))).toBe(false);
  expect(open).not.toHaveBeenCalled();
  expect(await sound.unlock(click)).toBe(true);
  flush();
  expect(audio.createOscillator).not.toHaveBeenCalled();
  send();
  flush();
  expect(audio.createOscillator).toHaveBeenCalledTimes(1);
});

it('gives the six cues distinct contours and fades each pluck back to silence', async () => {
  await sound.unlock(click);
  const master = audio.lastGain;
  expect(master.connect).toHaveBeenCalledWith(audio.destination);
  const contours = new Set<string>();
  for (const kind of [
    'note',
    'observation',
    'link',
    'reinforcement',
    'discovery',
    'resolution',
  ] as const) {
    send(kind);
    flush();
    const voice = audio.lastVoice;
    const envelope = audio.lastGain;
    expect(voice.connect).toHaveBeenCalledWith(envelope);
    expect(envelope.connect).toHaveBeenCalledWith(master);
    const start = audio.currentTime + 0.01;
    const end = envelope.gain.linearRampToValueAtTime.mock.calls[1]?.[1] ?? 0;
    expect(end - start).toBeGreaterThan(0.1);
    expect(end - start).toBeLessThan(0.4);
    expect(voice.start).toHaveBeenCalledWith(start);
    expect(voice.stop).toHaveBeenCalledWith(end);
    expect(envelope.gain.setValueAtTime).toHaveBeenCalledWith(0, start);
    expect(envelope.gain.linearRampToValueAtTime).toHaveBeenLastCalledWith(0, end);
    expect(envelope.gain.linearRampToValueAtTime.mock.calls[0]?.[0]).toBe(0.04);
    contours.add(
      JSON.stringify([
        voice.frequency.setValueAtTime.mock.calls[0]?.[0],
        voice.frequency.exponentialRampToValueAtTime.mock.calls[0]?.[0],
      ]),
    );
    voice.onended?.();
    expect(envelope.disconnect).toHaveBeenCalledOnce();
  }
  expect(contours.size).toBe(6);
});

it('combines 100 live events into one cue and ignores replays on either side', async () => {
  await sound.unlock(click);
  sound.play({ kind: 'resolution', replayed: true });
  flush();
  expect(audio.createOscillator).not.toHaveBeenCalled();
  send('observation', 99);
  send('resolution');
  expect(vi.getTimerCount()).toBe(1);
  flush();
  const start = audio.currentTime + 0.01;
  sound.play({ kind: 'resolution', replayed: true });
  flush();
  expect(audio.createOscillator).toHaveBeenCalledOnce();
  expect(audio.lastVoice.frequency.setValueAtTime).toHaveBeenCalledWith(587, start);
});

it('drops saturated batches without a queue and reuses a finished slot', async () => {
  await sound.unlock(click);
  for (let i = 0; i < 8; i++) {
    send('resolution');
    flush();
  }
  expect(audio.createOscillator).toHaveBeenCalledTimes(3);
  audio.lastVoice.onended?.();
  flush();
  expect(audio.createOscillator).toHaveBeenCalledTimes(3);
  send();
  flush();
  expect(audio.createOscillator).toHaveBeenCalledTimes(4);
});

it('adds a sparse low layer only by request and respects quiet mode', async () => {
  sound.configure({ layers: true, volume: 2 });
  await sound.unlock(click);
  const master = audio.lastGain;
  expect(master.gain.setValueAtTime).toHaveBeenCalledWith(1, audio.currentTime);
  send('link', 100);
  flush();
  expect(audio.createOscillator).toHaveBeenCalledTimes(2);
  expect(audio.lastVoice.frequency.setValueAtTime.mock.calls[0]?.[0]).toBe(196);
  expect(audio.lastGain.gain.linearRampToValueAtTime.mock.calls[0]?.[0]).toBe(0.012);
  sound.stop();
  send('link', 100);
  flush();
  expect(audio.createOscillator).toHaveBeenCalledTimes(3);
  sound.stop();
  audio.currentTime += 2;
  sound.configure({ quiet: true });
  expect(master.gain.setValueAtTime).toHaveBeenLastCalledWith(0.25, audio.currentTime);
  send('link', 100);
  flush();
  expect(audio.createOscillator).toHaveBeenCalledTimes(4);
  sound.stop();
  sound.configure({ quiet: false });
  send('link', 100);
  flush();
  expect(audio.createOscillator).toHaveBeenCalledTimes(6);
});

it.each([{ muted: true }, { volume: 0 }, { volume: -1 }, { volume: NaN }])(
  'cancels active and pending audio at %o and never catches up',
  async (change) => {
    await sound.unlock(click);
    send();
    flush();
    send();
    sound.configure(change);
    expect(audio.lastVoice.disconnect).toHaveBeenCalledOnce();
    send();
    sound.configure({ muted: false, volume: 0.2 });
    flush();
    expect(audio.createOscillator).toHaveBeenCalledOnce();
    send();
    flush();
    expect(audio.createOscillator).toHaveBeenCalledTimes(2);
  },
);

it('keeps an initial mute through unlock', async () => {
  sound.teardown();
  sound = createGraphSound({ muted: true });
  await sound.unlock(click);
  send();
  flush();
  expect(audio.createOscillator).not.toHaveBeenCalled();
});

it('silences a hidden tab immediately, including pending batches', async () => {
  const hidden = vi.spyOn(document, 'hidden', 'get').mockReturnValue(true);
  expect(await sound.unlock(click)).toBe(false);
  hidden.mockReturnValue(false);
  await sound.unlock(click);
  send();
  flush();
  send();
  hidden.mockReturnValue(true);
  document.dispatchEvent(new Event('visibilitychange'));
  send();
  expect(audio.lastVoice.disconnect).toHaveBeenCalledOnce();
  hidden.mockReturnValue(false);
  flush();
  expect(audio.createOscillator).toHaveBeenCalledOnce();
});

it('fails silently without Web Audio or when resume is denied', async () => {
  vi.stubGlobal('AudioContext', undefined);
  expect(await sound.unlock(click)).toBe(false);
  vi.stubGlobal('AudioContext', open);
  audio.state = 'suspended';
  audio.resume.mockRejectedValueOnce(new Error('denied'));
  expect(await sound.unlock(click)).toBe(false);
  expect(audio.close).toHaveBeenCalledOnce();
  send();
  flush();
  expect(audio.createOscillator).not.toHaveBeenCalled();
});

it('does not revive after unmount during resume', async () => {
  audio.state = 'suspended';
  const unlocking = sound.unlock(click);
  sound.teardown();
  audio.state = 'running';
  expect(await unlocking).toBe(false);
  expect(await sound.unlock(click)).toBe(false);
  send();
  flush();
  expect(audio.createOscillator).not.toHaveBeenCalled();
});

it('keeps the replacement context when an earlier resume fails late', async () => {
  audio.state = 'suspended';
  let rejectLate!: (reason: Error) => void;
  const late = new Promise<void>((_, reject) => {
    rejectLate = reject;
  });
  audio.resume.mockReturnValueOnce(late).mockRejectedValueOnce(new Error('device lost'));
  const pending = sound.unlock(click);
  expect(await sound.unlock(click)).toBe(false);
  audio = new FakeAudio();
  expect(await sound.unlock(click)).toBe(true);
  rejectLate(new Error('old device closed'));
  expect(await pending).toBe(false);
  send();
  flush();
  expect(audio.createOscillator).toHaveBeenCalledOnce();
});

it('stays locked when hidden during resume', async () => {
  audio.state = 'suspended';
  const unlocking = sound.unlock(click);
  const hidden = vi.spyOn(document, 'hidden', 'get').mockReturnValue(true);
  audio.state = 'running';
  expect(await unlocking).toBe(false);
  hidden.mockReturnValue(false);
  send();
  flush();
  expect(audio.createOscillator).not.toHaveBeenCalled();
});

it('releases listeners, nodes and timers over repeated mounts', async () => {
  const add = vi.spyOn(document, 'addEventListener');
  const remove = vi.spyOn(document, 'removeEventListener');
  for (let i = 0; i < 4; i++) {
    audio = new FakeAudio();
    sound = createGraphSound();
    await sound.unlock(click);
    await sound.unlock(click);
    send();
    flush();
    send();
    sound.teardown();
    sound.teardown();
    flush();
    expect(audio.close).toHaveBeenCalledOnce();
    expect(audio.createOscillator).toHaveBeenCalledOnce();
    expect(audio.lastVoice.disconnect).toHaveBeenCalledOnce();
    expect(audio.onstatechange).toBeNull();
    expect(vi.getTimerCount()).toBe(0);
  }
  expect(open).toHaveBeenCalledTimes(4);
  const added = add.mock.calls.filter(([name]) => name === 'visibilitychange');
  expect(added).toHaveLength(4);
  expect(remove.mock.calls.filter(([name]) => name === 'visibilitychange')).toEqual(added);
});

it('stops pending and active cues without locking future playback', async () => {
  await sound.unlock(click);
  send();
  flush();
  send();
  sound.stop();
  expect(audio.lastVoice.disconnect).toHaveBeenCalledOnce();
  flush();
  expect(audio.createOscillator).toHaveBeenCalledOnce();
  send();
  flush();
  expect(audio.createOscillator).toHaveBeenCalledTimes(2);
});

it('drops interrupted playback and does not resume audio on incoming events', async () => {
  await sound.unlock(click);
  send();
  flush();
  send();
  audio.state = 'suspended';
  audio.onstatechange?.();
  expect(audio.lastVoice.disconnect).toHaveBeenCalledOnce();
  send();
  flush();
  expect(audio.resume).not.toHaveBeenCalled();
  expect(audio.createOscillator).toHaveBeenCalledOnce();
});

it('makes a busy layer yield its slot to a resolution', async () => {
  sound.configure({ layers: true });
  await sound.unlock(click);
  send('note', 4);
  flush();
  const layer = audio.lastVoice;
  send();
  flush();
  send('resolution');
  flush();
  expect(layer.disconnect).toHaveBeenCalledOnce();
  expect(audio.lastVoice.frequency.setValueAtTime).toHaveBeenCalledWith(
    587,
    audio.currentTime + 0.01,
  );
});

it.each([{ quiet: true }, { layers: false }])('cuts an active low layer at %o', async (change) => {
  sound.configure({ layers: true });
  await sound.unlock(click);
  send('note', 4);
  flush();
  expect(audio.createOscillator).toHaveBeenCalledTimes(2);
  sound.configure(change);
  expect(audio.lastVoice.disconnect).toHaveBeenCalledOnce();
  expect(audio.firstVoice?.disconnect).not.toHaveBeenCalled();
});

it('smooths volume changes during a cue and stops immediately at zero', async () => {
  await sound.unlock(click);
  const master = audio.lastGain;
  send('resolution');
  flush();
  sound.configure({ volume: 0.2 });
  expect(master.gain.setTargetAtTime).toHaveBeenCalledWith(0.2, audio.currentTime, 0.005);
  sound.configure({ volume: 0 });
  expect(audio.lastVoice.disconnect).toHaveBeenCalledOnce();
});

it('uses the replacement audio clock after a failed resume', async () => {
  sound.configure({ layers: true });
  await sound.unlock(click);
  audio.currentTime = 600;
  send('note', 4);
  flush();
  expect(audio.createOscillator).toHaveBeenCalledTimes(2);
  audio.state = 'suspended';
  audio.resume.mockRejectedValueOnce(new Error('device lost'));
  expect(await sound.unlock(click)).toBe(false);
  audio = new FakeAudio();
  await sound.unlock(click);
  send('note', 4);
  flush();
  expect(audio.createOscillator).toHaveBeenCalledTimes(2);
});
