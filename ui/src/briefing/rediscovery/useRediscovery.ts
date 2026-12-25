// The line of the day for one viewer and one project: chosen once, kept while the day
// lasts, and looked at again before it is shown (check.ts).
//
// - The day already has a line (state.ts): that one, or nothing. Another is not picked in
//   its place when it was dismissed, or cannot be shown any more: one a day.
// - It has none yet: the best candidate that passes the look. It becomes the line of the
//   day when it is shown, not before.
// - Everything else is silence, and the card draws nothing.

import { useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react';

import type { ApiClient } from '../../api/client';
import type { Loaded } from '../load';
import { sameRef, type LineRef } from '../memory';
import { scopeKey } from '../scope';
import { candidatesOf, nextOf, type Candidate } from './candidates';
import { checkCandidate, type PickedLine, type Verdict } from './check';
import { useLocalDay } from './day';
import { rulesOf, type Exclusions, type Rules } from './exclusions';
import {
  choicesOf,
  dueSince,
  forgetOld,
  rememberShown,
  shownOn,
  useRediscoveryState,
  type RediscoveryHandle,
} from './state';

/** The most candidates looked at for one reading: each costs a call or more. */
export const TRIES = 3;

export interface RediscoveryInput {
  api: ApiClient;
  /** The signed-in identity, `session.caller.actor`. What is remembered is kept under it. */
  viewer: string;
  /** The vaults that identity reads, `session.vaults.read`. */
  readable: readonly string[];
  /** What the briefing read of the project (`useProject`); undefined until it has. */
  loaded: Loaded | undefined;
  /** What must never be offered, besides what the person excluded on the card. */
  exclusions?: Exclusions | undefined;
}

export interface Rediscovery extends RediscoveryHandle {
  /** Today, where the reader is. */
  day: string;
  /** The line to show; undefined when the card has nothing to say. */
  pick: PickedLine | undefined;
  /** What is left out: the caller's exclusions and the person's own. */
  rules: Rules;
}

// How often the page came back to the front: what is on it is then looked at again.
let returns = 0;
function watchReturn(changed: () => void): () => void {
  const onChange = () => {
    if (document.visibilityState === 'hidden') return;
    returns += 1;
    changed();
  };
  document.addEventListener('visibilitychange', onChange);
  return () => {
    document.removeEventListener('visibilitychange', onChange);
  };
}

const refOf = ({ at }: Candidate) => ({ note: at.note, line: at.id });

export function useRediscovery(input: RediscoveryInput): Rediscovery {
  const { api, viewer, readable, loaded, exclusions } = input;
  const handle = useRediscoveryState(viewer);
  const { state, update } = handle;
  const day = useLocalDay();
  const turn = useSyncExternalStore(watchReturn, () => returns);

  const vault = loaded?.scope.vault;
  const project = loaded ? scopeKey(loaded.scope) : '';
  const open = vault !== undefined && !state.off && readable.includes(vault);
  // The caller may pass a new object with the same exclusions on every render: the rules
  // stay one object for as long as they say the same.
  const own = vault === undefined ? undefined : choicesOf(state, vault);
  const asked = rulesOf(exclusions ?? {}, { notes: own?.notes, folders: own?.folders });
  const [rules, setRules] = useState(asked);
  if (rules.key !== asked.key) setRules(asked);

  // What no longer has to rest is not kept, in whichever project it was.
  useEffect(() => {
    update((before) => forgetOld(before, day));
  }, [update, day]);

  const candidates = useMemo(
    () => (open && loaded ? candidatesOf(loaded, { viewer, day, state, rules }) : []),
    [open, loaded, viewer, day, state, rules],
  );

  // One round of looking: what the answers below belong to. An answer of another round is
  // never shown, so nothing stays behind when the project, the person, the day or an
  // exclusion changes.
  const round = JSON.stringify([viewer, project, day, state.onThisDay, rules.key]);
  const [refused, setRefused] = useState<{
    round: string;
    loaded: Loaded | undefined;
    refs: LineRef[];
  }>({ round, loaded, refs: [] });
  const refusals = refused.round === round && refused.loaded === loaded ? refused.refs : [];

  const saved = shownOn(state, project, day);
  const target = saved
    ? candidates.find((candidate) => sameRef(refOf(candidate), saved))
    : refusals.length < TRIES
      ? nextOf(candidates, state, project, day).find(
          (candidate) => !refusals.some((ref) => sameRef(ref, refOf(candidate))),
        )
      : undefined;
  const key = target ? JSON.stringify([round, target.at.note, target.at.id]) : null;

  const [answer, setAnswer] = useState<{ key: string; verdict: Verdict } | null>(null);
  // An answer goes as soon as it is not asked for: a vault that is readable again, or a
  // card that is turned on again, is looked at first, and shows nothing until then.
  if (answer && answer.key !== key) setAnswer(null);
  // A look starts for a line and a reading, with the rest as it is then. Recording the
  // line of the day changes the state, and does not start another.
  const latest = useRef({ target, rules, state, saved });
  useEffect(() => {
    latest.current = { target, rules, state, saved };
  });
  useEffect(() => {
    const now = latest.current;
    const candidate = now.target;
    // A page nobody sees spends no line: the look waits until it is shown (`turn`).
    if (key === null || !loaded || !candidate || document.visibilityState === 'hidden') return;
    const controller = new AbortController();
    const { vault: id } = loaded.scope;
    checkCandidate(api, loaded, candidate, {
      day,
      rules: now.rules,
      onThisDay: now.state.onThisDay,
      due: (ref) => dueSince(now.state, id, project, day, ref),
      signal: controller.signal,
    }).then(
      (verdict) => {
        if (controller.signal.aborted) return;
        // Nobody saw it: the page was left meanwhile. It is looked at again on return.
        if (verdict.ok && !now.saved && document.visibilityState === 'hidden') return;
        setAnswer({ key, verdict });
        if (!verdict.ok && verdict.why === 'refused' && !now.saved) {
          const ref = refOf(candidate);
          setRefused((before) =>
            before.round === round && before.loaded === loaded
              ? { ...before, refs: [...before.refs, ref] }
              : { round, loaded, refs: [ref] },
          );
        }
      },
      () => undefined,
    );
    return () => {
      controller.abort();
    };
  }, [api, loaded, key, round, project, day, turn]);

  const verdict = key !== null && answer?.key === key ? answer.verdict : undefined;
  const pick = verdict?.ok ? verdict.pick : undefined;
  // What is on the page is the line of the day: also right after Forget, which leaves it
  // there, so that no other one follows when it is dismissed.
  const scope = loaded?.scope;
  const isSaved = saved !== undefined;
  useEffect(() => {
    if (pick && scope && !isSaved) update((before) => rememberShown(before, scope, day, pick));
  }, [pick, scope, isSaved, day, update]);
  return { ...handle, day, rules, pick };
}
