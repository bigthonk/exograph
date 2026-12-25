// The claims that live writes reinforced, while Live is on. A write is looked at once: its
// new lines are asked what they point at, and only a claim they endorse, or one shown here
// that they touch, is read (reinforce.ts). A replay asks nothing.

import { useCallback, useEffect, useState } from 'react';

import type { ApiClient } from '../../api/client';
import type { Link } from '../../api/generated';
import { readToken } from '../../api/token';
import { subscribeLiveEvents } from '../../live/bus';
import { agentName } from '../../live/format';
import { isOwnCall } from '../../live/own';
import type { LiveEvent } from '../../live/types';
import { EVIDENCE_LINES, evidenceFor } from '../live/evidence';
import { arrivals, lineKey, type LineId } from '../resonance';
import type { TrailStep } from '../trails';
import { MAX_STEPS } from '../trails/useTrails';
import { lineOf, linksOf, noteId, weigh, type Weighed } from './reinforce';

/** The claims kept, newest first. */
export const MAX_CLAIMS = 3;
/** Writes waiting to be looked at. In a burst, those past it are left out. */
export const MAX_WRITES = 6;
/** Claims read for one write, beside those shown already. */
const CLAIMS_A_WRITE = 2;
/** For how long a call of this page's may take to come back on the stream. */
const OWN_READ_MS = 15_000;

export interface Reinforced extends Weighed {
  /** Counts the times something new came. The map marks the newest. */
  id: number;
  /** When that was (`performance.now()`). */
  at: number;
  /** When its records were last read. */
  read: Date;
}

const NONE: { claims: readonly Reinforced[]; newest: number } = { claims: [], newest: 0 };
/** Never counted anew: the map tells news by its number, whatever the session. */
let count = 0;

interface Reinforcement {
  claims: readonly Reinforced[];
  /** The number of the last news. When its claim is gone, an older one is no news again. */
  newest: number;
  /** Whether a step is one of the reads made here, which are no assistant's. */
  isOwnRead: (step: TrailStep) => boolean;
}

export function useReinforcement(
  on: boolean,
  api: Pick<ApiClient, 'call'>,
  viewer: readonly string[],
  /** Starts over, and forgets everything, when it changes. */
  scope: string,
  /** Whether a call came too late to be news (`LiveStory.isLate`). */
  isLate: (time: string, wall: number) => boolean,
): Reinforcement {
  const [{ claims, newest }, setClaims] = useState(NONE);
  const [own] = useState(() => new Set<string>());

  useEffect(() => {
    if (!on) return;
    const { signal, abort } = control();
    const token = readToken();
    const shown = new Map<string, Reinforced>();
    /** When each note was read here, for the calls that have not come back yet. */
    const reading = new Map<string, number[]>();
    let waiting = 0;
    let last = Promise.resolve();

    const look = async (claim: LineId, lines: readonly LineId[], links: readonly Link[]) => {
      const found = await weigh(api, claim, { lines, links }, signal, (note) => {
        const key = noteId(note);
        reading.set(key, [...(reading.get(key) ?? []), performance.now()]);
      });
      if (!found || signal.aborted || readToken() !== token) return;
      const key = lineKey(claim);
      const news = arrivals(found.before, found.resonance).length > 0;
      const mark = news
        ? { id: (count += 1), at: performance.now(), before: found.before }
        : shown.get(key);
      if (!mark) return;
      const { id, at, before } = mark;
      shown.set(key, { ...found, id, at, before, read: new Date() });
      // What was taken back is not listed as reinforced.
      if (!found.resonance.reinforced) shown.delete(key);
      const kept = [...shown].sort(([, a], [, b]) => b.id - a.id).slice(0, MAX_CLAIMS);
      for (const each of shown.keys()) if (!kept.some(([k]) => k === each)) shown.delete(each);
      setClaims({ claims: kept.map(([, each]) => each), newest: count });
    };

    const study = async (event: LiveEvent) => {
      const { write } = event;
      if (!write) return;
      // The trails ask for the evidence too, and the call is one. It waits for the index.
      await evidenceFor(event, api, { replayed: false, signal, viewer: token ?? '' });
      const lines = write.line_ids
        .slice(0, EVIDENCE_LINES)
        .map((line_id) => ({ vault: write.vault, note: write.note, line_id }));
      const links: Link[] = [];
      for (const line of lines) {
        // An aborted lookup of evidence answers like one that found nothing.
        if (signal.aborted) return;
        const found = await linksOf(api, line, signal);
        if (!found) return;
        links.push(...found);
      }
      const endorsed = links
        .filter(({ kind, name }) => kind === 'relation' && name === 'endorses')
        .map(({ to }) => lineOf(to));
      const pointed = new Set(links.map(({ to }) => lineOf(to)).map((to) => to && lineKey(to)));
      const touched = [...shown.values()]
        .filter(
          ({ notes, resonance }) =>
            notes.has(noteId(write)) || [...resonance.lines.keys()].some((key) => pointed.has(key)),
        )
        .map(({ resonance }) => resonance.claim);
      const about = new Map(
        [...touched, ...endorsed].flatMap((claim) => (claim ? [[lineKey(claim), claim]] : [])),
      );
      for (const claim of [...about.values()].slice(0, touched.length + CLAIMS_A_WRITE)) {
        await look(claim, lines, links);
      }
    };

    const stop = subscribeLiveEvents((event, { replayed }) => {
      if (replayed) return;
      const late = isLate(event.t, Date.now());
      const { subject } = event;
      if (event.tool === 'read' && subject?.vault && subject.note && isOwnCall(event, viewer)) {
        const note = { vault: subject.vault, note: subject.note };
        const now = performance.now();
        const [mine, ...rest] = (reading.get(noteId(note)) ?? []).filter(
          (at) => now - at < OWN_READ_MS,
        );
        reading.set(noteId(note), rest);
        if (mine !== undefined) {
          own.add(stepKey(event.t, agentName(event), note));
          // More than the steps kept at any time.
          if (own.size > 4 * MAX_STEPS) own.delete([...own][0] ?? '');
        }
      }
      if (late || !event.ok || !event.write?.line_ids.length || waiting >= MAX_WRITES) return;
      waiting += 1;
      last = last
        .then(() => (signal.aborted ? undefined : study(event)))
        // What could not be read is not said to be reinforced.
        .catch(() => undefined)
        .finally(() => {
          waiting -= 1;
        });
    });
    return () => {
      stop();
      abort();
      setClaims(NONE);
    };
  }, [on, api, viewer, scope, own, isLate]);

  const isOwnRead = useCallback(
    ({ tool, time, actor, pulse }: TrailStep) => {
      const [place] = pulse.places;
      const { vault, note } = place ?? {};
      return (
        tool === 'read' &&
        vault !== undefined &&
        note !== undefined &&
        own.has(stepKey(time, actor, { vault, note }))
      );
    },
    [own],
  );
  return { claims, newest, isOwnRead };
}

function stepKey(
  time: string,
  actor: string | undefined,
  note: { vault: string; note: string },
): string {
  return `${time}\u0000${actor ?? ''}\u0000${noteId(note)}`;
}

function control() {
  const controller = new AbortController();
  return {
    signal: controller.signal,
    abort: () => {
      controller.abort();
    },
  };
}
