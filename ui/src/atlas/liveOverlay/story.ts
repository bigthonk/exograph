// Which layer draws what of a live event, so that each is highlighted once. Four of them
// could: the trails (a call, and a write's evidence), growth (the notes and links the index
// adds after a write, ../growth.ts), the reinforcement of a claim, and a replay of any of it.
//
// - A write rings its note when the map has it. A new note is left to growth, which blooms
//   it once it is indexed.
// - A link that both a write's evidence and growth could draw goes to the first of the two.
// - While a replay plays, the map's trails are the replay's, and a live call is listed only.
// - A call that a stream brings late, after a break, is listed and not played as news.
//
// What becomes of a step is decided once, so a vault that loads, or a filter that changes,
// sets off nothing a second time.

import type { FiringPlace } from '../firing';
import { GROWN_AT_ONCE, type Additions } from '../growth';
import type { Scene, SceneEdge } from '../model';
import type { Project, TrailStep } from '../trails';
import { MAX_STROKES } from '../trails/painter';
import { endOf } from '../trails/scene';
import { placeKey } from '../trails/types';

/** For how long two layers may tell the same link: past the last reading after a write. */
export const SAME_LINK_MS = 20_000;
/** A write that arrives this soon after its new note bloomed is the one that made it. */
const SAME_NOTE_MS = 1_000;
/** How long evidence waits for the note it starts from to come onto the map. */
export const WAIT_MS = 20_000;
/** A call this much later than the quickest one is not news any more. */
export const LATE_MS = 8_000;

export interface StoryView {
  scene: Pick<Scene, 'vaults' | 'world'>;
  project: Project;
  /** `ending`: the last call of a replay has been played, and its marks still fade. */
  replay: 'none' | 'playing' | 'ending';
}

const NONE: readonly TrailStep[] = [];

/** A note whose vault has no notes drawn stands at its vault, where the map counts it. */
export function standing(place: FiringPlace, scene: StoryView['scene']): FiringPlace {
  const { vault, note } = place;
  return vault !== undefined &&
    note !== undefined &&
    !scene.vaults.has(vault) &&
    scene.world.byId.has(vault)
    ? { vault }
    : place;
}

function distinct(places: readonly FiringPlace[]): FiringPlace[] {
  return [...new Map(places.map((place) => [placeKey(place), place])).values()];
}

const linkKey = (from: FiringPlace, to: FiringPlace) => JSON.stringify([from, to].map(placeKey));

function forget(times: Map<string, number>, now: number) {
  for (const [key, at] of times) if (now - at >= SAME_LINK_MS) times.delete(key);
}

/** Whether `times` has the key, which one step answers for once. */
function take(times: Map<string, number>, key: string): boolean {
  return times.delete(key);
}

export class LiveStory {
  private seen = new Set<string>();
  private drawn = NONE;
  private waiting: Array<{ step: TrailStep; since: number }> = [];
  /** When growth drew each new note, and each link, and evidence each link. */
  private readonly bloomed = new Map<string, number>();
  private readonly grown = new Map<string, number>();
  private readonly told = new Map<string, number>();
  /** The shortest time a call took to get here: what the two clocks differ by, at most. */
  private lag = Infinity;
  /** When the calls that came late finished: their evidence is no news either. */
  private late = new Set<string>();
  private readonly listeners = new Set<() => void>();

  readonly subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  };

  /** The steps the map plays: the same array while nothing changes. */
  readonly playing = () => this.drawn;

  /**
   * Takes the steps kept, and decides what the map plays of the new ones. `now` is the
   * clock of the steps, `wall` the time of day.
   */
  follow(steps: readonly TrailStep[], view: StoryView, now: number, wall: number) {
    for (const times of [this.bloomed, this.grown, this.told]) forget(times, now);
    const playing = view.replay === 'playing';
    const kept = new Set(steps.map(({ id }) => id));
    const fresh = steps.filter(({ id }) => !this.seen.has(id));
    this.seen = kept;
    this.late = new Set(steps.flatMap(({ time }) => (this.late.has(time) ? [time] : [])));

    const shows = ({ source }: TrailStep) =>
      source === 'replay' ? view.replay !== 'none' : !playing;
    let drawn = this.drawn.filter((step) => kept.has(step.id) && shows(step));
    const coming = [
      ...this.waiting.filter(({ step, since }) => kept.has(step.id) && now - since < WAIT_MS),
      ...fresh.map((step) => ({ step, since: now })),
    ];
    this.waiting = [];
    for (const { step, since } of coming) {
      const late = step.source === 'live' && this.isLate(step, wall);
      if (late || !shows(step)) continue;
      const played = this.cast(step, view, now);
      if (played === 'later') this.waiting.push({ step, since });
      if (played === 'later' || played === null) continue;
      // The first live call after a replay takes the map back.
      if (step.source === 'live') drawn = drawn.filter(({ source }) => source === 'live');
      drawn.push(since === now ? played : { ...played, at: now });
    }
    const same =
      drawn.length === this.drawn.length && drawn.every((step, i) => step === this.drawn[i]);
    if (same) return;
    this.drawn = drawn;
    for (const listener of this.listeners) listener();
  }

  /** Hears what growth is about to draw; gives back the links evidence has drawn. */
  readonly grew = (changes: Additions, now = performance.now()): ReadonlySet<SceneEdge> => {
    for (const { note } of changes.notes) {
      this.bloomed.set(placeKey({ vault: note.vault, note: note.path }), now);
    }
    const told = new Set<SceneEdge>();
    const drawn: string[] = [];
    for (const edge of changes.edges) {
      const to = endOf(edge);
      if (!to) continue;
      const key = linkKey({ vault: edge.from.note.vault, note: edge.from.note.path }, to);
      if (take(this.told, key)) told.add(edge);
      else if (drawn.length < GROWN_AT_ONCE) drawn.push(key);
    }
    for (const key of drawn) this.grown.set(key, now);
    return told;
  };

  /** After a stream was away it brings what it missed. Clocks that differ count for nothing. */
  private isLate(step: TrailStep, wall: number): boolean {
    if (step.pulse.kind === 'evidence') return this.late.has(step.time);
    const lag = wall - Date.parse(step.time);
    if (!Number.isFinite(lag)) return false;
    this.lag = Math.min(this.lag, lag);
    if (lag - this.lag <= LATE_MS) return false;
    this.late.add(step.time);
    return true;
  }

  /** The step as the map plays it: null when another layer does, or there is no place for it. */
  private cast(
    step: TrailStep,
    { scene, project }: StoryView,
    now: number,
  ): TrailStep | 'later' | null {
    const { kind, places, from } = step.pulse;
    const at = (place: FiringPlace) => standing(place, scene);
    const isUp = (place: FiringPlace) => project(place).state !== 'missing';
    const isLive = step.source === 'live';
    const stand = distinct(places.map(at));
    if (kind === 'write') {
      const bloomed = (place: FiringPlace) =>
        isLive && now - (this.bloomed.get(placeKey(place)) ?? -Infinity) < SAME_NOTE_MS;
      const news = stand.filter((place) => isUp(place) && !bloomed(place));
      return news.length > 0 ? { ...step, pulse: { kind, places: news } } : null;
    }
    if (!from) return { ...step, pulse: { kind, places: stand } };
    const start = at(from);
    if (kind !== 'evidence') {
      // Nothing is drawn from a vault's middle: the links are of a note in it.
      return start === from
        ? { ...step, pulse: { kind, places: stand, from } }
        : { ...step, pulse: { kind, places: distinct([start, ...stand]) } };
    }
    // The write has rung the vault already.
    if (start !== from) return null;
    if (!isUp(from)) return 'later';
    // A replay draws again what was drawn: it takes no link from the live layers.
    const rest = stand.filter((place) => !(isLive && take(this.grown, linkKey(from, place))));
    const strokes = rest.filter((place) => project(place).state === 'shown').slice(0, MAX_STROKES);
    if (isLive) for (const place of strokes) this.told.set(linkKey(from, place), now);
    return rest.length > 0 ? { ...step, pulse: { kind, places: rest, from } } : null;
  }
}
