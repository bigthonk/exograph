// What a person chose about topics and gaps, in this browser only: topics they excluded,
// and themes and gaps they dismissed. Kept per identity and vault, under one key of
// `localStorage`; nothing is sent anywhere. With storage off it lasts as long as the page.
//
// Unlike the briefing's own memory (../memory.ts), which holds references only, this holds
// words: a topic's key is its word or two, because nothing else would tell it again.
// `forgetChoices` removes all of it for an identity.
//
// Excluding is for good: no line that holds the topic is counted among the themes or
// quoted. Dismissing is until there is news: a theme comes back with a line from a later
// day, a gap when its verdict changes.

import { useCallback, useSyncExternalStore } from 'react';

import type { EvidenceGap, Verdict } from './gaps';
import type { Theme } from './themes';

export const STORAGE_KEY = 'exograph.briefing.themes';

/**
 * The most dismissals kept of each kind, for one vault; the oldest go first. Excluded
 * topics have no limit: one that lapsed would show a person what they asked not to see.
 */
export const MAX_KEPT = 200;

/** Lists of pairs, not records: a topic can be a word such as `constructor`. */
export interface Choices {
  /** Topics never to offer, each as the notes wrote it when it was excluded. */
  excluded: ReadonlyArray<readonly [key: string, label: string]>;
  /** Dismissed themes, each with the day of its newest line then. */
  themes: ReadonlyArray<readonly [key: string, last: string]>;
  /** Dismissed gaps, each with the verdict it had. */
  gaps: ReadonlyArray<readonly [key: string, verdict: Verdict]>;
}

export const NO_CHOICES: Choices = { excluded: [], themes: [], gaps: [] };

// ---- changes, as pure functions ----

type Pairs<T> = ReadonlyArray<readonly [string, T]>;

function without<T>(pairs: Pairs<T>, key: string): Pairs<T> {
  return pairs.filter(([k]) => k !== key);
}

function withPair<T>(pairs: Pairs<T>, key: string, value: T): Pairs<T> {
  return [...without(pairs, key), [key, value] as const].slice(-MAX_KEPT);
}

export function excludeTopic(choices: Choices, { key, label }: Pick<Theme, 'key' | 'label'>) {
  return { ...choices, excluded: [...without(choices.excluded, key), [key, label] as const] };
}

export function includeTopic(choices: Choices, key: string): Choices {
  return { ...choices, excluded: without(choices.excluded, key) };
}

export function dismissTheme(choices: Choices, theme: Pick<Theme, 'key' | 'latest'>): Choices {
  return { ...choices, themes: withPair(choices.themes, theme.key, theme.latest) };
}

/** Offers a theme again, whichever of its names it was dismissed under. */
export function restoreTheme(choices: Choices, theme: Theme): Choices {
  const keys = keysOf(theme);
  return { ...choices, themes: choices.themes.filter(([key]) => !keys.has(key)) };
}

/** Every key a theme or an expectation goes by. */
export function keysOf({ key, also }: { key: string; also: readonly string[] }): Set<string> {
  return new Set([key, ...also]);
}

/** One finding is dismissed at a time, whichever copy of the question it was dismissed under. */
export function dismissGap(choices: Choices, gap: EvidenceGap): Choices {
  const { gaps } = restoreGap(choices, gap);
  return { ...choices, gaps: withPair(gaps, gap.expectation.key, gap.verdict) };
}

export function restoreGap(choices: Choices, { expectation }: EvidenceGap): Choices {
  const keys = keysOf(expectation);
  return { ...choices, gaps: choices.gaps.filter(([key]) => !keys.has(key)) };
}

/**
 * Whether a theme was dismissed and has no line from a later day. A theme can change its
 * name as lines join it, so one it was dismissed under and now only goes with counts too.
 */
export function isThemeDismissed(choices: Choices, theme: Theme): boolean {
  const keys = keysOf(theme);
  return choices.themes.some(([key, last]) => keys.has(key) && theme.latest <= last);
}

export function isGapDismissed(choices: Choices, gap: EvidenceGap): boolean {
  const keys = keysOf(gap.expectation);
  return choices.gaps.some(([key, verdict]) => keys.has(key) && verdict === gap.verdict);
}

// ---- reading what was stored: anything may be there ----

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value);

const VERDICTS: readonly unknown[] = ['missing', 'stale', 'thin', 'unknown'] satisfies Verdict[];

function pairsOf<T extends string>(
  value: unknown,
  valid: (second: string) => second is T,
): Pairs<T> {
  if (!Array.isArray(value)) return [];
  return value.flatMap((pair: unknown) => {
    if (!Array.isArray(pair)) return [];
    const [key, second] = pair as unknown[];
    return typeof key === 'string' && typeof second === 'string' && valid(second)
      ? [[key, second] as const]
      : [];
  });
}

/** What one vault's entry holds; anything that is not as written above is left out. */
export function parseChoices(value: unknown): Choices {
  if (!isRecord(value)) return NO_CHOICES;
  const { excluded, themes, gaps } = value;
  return {
    excluded: pairsOf(excluded, (label): label is string => label !== ''),
    themes: pairsOf(themes, (day): day is string => /^\d{4}-\d{2}-\d{2}$/.test(day)).slice(
      -MAX_KEPT,
    ),
    gaps: pairsOf(gaps, (verdict): verdict is Verdict => VERDICTS.includes(verdict)).slice(
      -MAX_KEPT,
    ),
  };
}

// ---- the store ----
//
// The text in storage is read again before each change, so a change adds to what another
// tab wrote before it. Two tabs that write at the same moment can still lose one change.

type Stored = Map<string, Map<string, Choices>>;

function parseStored(text: string | null): Stored {
  const stored: Stored = new Map();
  try {
    const parsed: unknown = JSON.parse(text ?? 'null');
    if (!isRecord(parsed) || parsed['v'] !== 1 || !isRecord(parsed['callers'])) return stored;
    for (const [actor, vaults] of Object.entries(parsed['callers'])) {
      if (!isRecord(vaults)) continue;
      stored.set(
        actor,
        new Map(Object.entries(vaults).map(([vault, value]) => [vault, parseChoices(value)])),
      );
    }
  } catch {
    // It holds something else: start from nothing.
  }
  return stored;
}

function textOf(stored: Stored): string {
  const callers = Object.fromEntries(
    [...stored].map(([actor, vaults]) => [actor, Object.fromEntries(vaults)]),
  );
  return JSON.stringify({ v: 1, callers });
}

/**
 * What storage refused to keep: it holds for as long as the page, or until another tab
 * writes. What is stored then is newer, and may be that a person asked to forget.
 */
let refused: string | undefined;
let read: { text: string | null; stored: Stored } = { text: null, stored: new Map() };
const listeners = new Set<() => void>();

function current(): Stored {
  let text: string | null;
  try {
    text = refused ?? window.localStorage.getItem(STORAGE_KEY);
  } catch {
    text = null;
  }
  // The same text gives the same objects, as `useSyncExternalStore` asks.
  if (text !== read.text) read = { text, stored: parseStored(text) };
  return read.stored;
}

function write(stored: Stored): void {
  const text = stored.size === 0 ? null : textOf(stored);
  try {
    if (text === null) window.localStorage.removeItem(STORAGE_KEY);
    else window.localStorage.setItem(STORAGE_KEY, text);
    refused = undefined;
  } catch {
    refused = text ?? '';
  }
  for (const listener of listeners) listener();
}

// For as long as the page, also while no panel is on it: `refused` outlives the panel.
window.addEventListener('storage', (event) => {
  if (event.key !== null && event.key !== STORAGE_KEY) return;
  refused = undefined;
  for (const listener of listeners) listener();
});

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

export function choicesOf(actor: string, vault: string): Choices {
  return current().get(actor)?.get(vault) ?? NO_CHOICES;
}

export function updateChoices(
  actor: string,
  vault: string,
  change: (choices: Choices) => Choices,
): void {
  const stored = current();
  const next = new Map(stored);
  next.set(actor, new Map(stored.get(actor)).set(vault, change(choicesOf(actor, vault))));
  write(next);
}

/** Removes everything kept for an identity, in every vault. */
export function forgetChoices(actor: string): void {
  const next = new Map(current());
  next.delete(actor);
  write(next);
}

export interface ChoicesHandle {
  choices: Choices;
  update: (change: (choices: Choices) => Choices) => void;
}

/** An identity's choices in one vault, and the way to change them. */
export function useChoices(actor: string, vault: string): ChoicesHandle {
  const choices = useSyncExternalStore(subscribe, () => choicesOf(actor, vault));
  const update = useCallback(
    (change: (choices: Choices) => Choices) => {
      updateChoices(actor, vault, change);
    },
    [actor, vault],
  );
  return { choices, update };
}
