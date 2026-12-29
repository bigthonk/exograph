import { replacementWords } from '../../provenance/compose';
import { linkTarget, parseLine, textParts } from '../../provenance/model';
import type { NoteLoc } from '../../api/generated';
import type { Citation, Evidence, ReviewInput } from './compose';
import type { reviewPeriod } from './period';

type Window = NonNullable<ReturnType<typeof reviewPeriod>>;

function step(source: Citation) {
  const parsed = parseLine(source.excerpt);
  const written = parsed.stamp?.date;
  const words = replacementWords(parsed);
  if (!source.loc.line_id || source.provenance !== 'stated' || !words || written?.length !== 10)
    return null;
  const { category, effective, date } = parsed;
  const record = { source, written, words, effective, date };
  if (category === 'decision') return { ...record, replaces: null };
  if (category !== 'supersedes' && category !== 'superseded') return null;
  const targets = textParts(parsed.body)
    .flatMap((part) => (part.kind === 'link' ? [linkTarget(part.target)] : []))
    .filter((link) => link.lineId);
  const [target] = targets;
  if (targets.length !== 1 || !target?.title || !target.lineId) return null;
  return { ...record, replaces: { title: target.title, id: target.lineId } };
}

type Step = NonNullable<ReturnType<typeof step>>;
export interface Chain {
  steps: Step[];
  sources: Citation[];
}

export interface Report {
  sources: Citation[] | null;
  item: Evidence;
}

function keyOf({ vault, note, checksum, line_id }: NoteLoc) {
  return JSON.stringify([vault, note, checksum, line_id]);
}

// A second report must never drop an objection or bring back a withheld claim.
function referencesOf(reports: Report[]) {
  const objections = new Map<string, Citation[] | null>();
  const withSpan = new Map<string, NoteLoc>();
  for (const { item, sources } of reports) {
    for (const source of sources ?? []) {
      if (!source.contrary && source.loc.lines) withSpan.set(keyOf(source.loc), source.loc);
    }
    const line = item.sources.at(-1);
    if (!line?.line_id) continue;
    const key = keyOf(line);
    const previous = objections.get(key);
    if (!sources || previous === null) objections.set(key, null);
    else objections.set(key, [...(previous ?? []), ...sources.filter((s) => s.contrary)]);
  }
  return { objections, withSpan };
}

/** Briefing supplies the surviving replacement and its immediate predecessor.
 * Their resolved edge tells us which note the pointer title names. Follow only
 * that title in that revision, through the same viewer-filtered reader. */
export function decisionHistory(
  reports: Report[],
  window: Window,
  read: ReviewInput['readSource'],
) {
  const chains = new Map<string, Chain>();
  const { objections, withSpan } = referencesOf(reports);
  let incomplete = !window.full;
  for (const { sources, item } of reports) {
    if (!sources) {
      incomplete = true;
      continue;
    }
    if (item.theme !== 'view') continue;
    const supporting = sources.filter((line) => !line.contrary);
    const [before, after] = supporting;
    // A personal reflection can have a single source and no replacement edge.
    if (before && !after) {
      const { category } = parseLine(before.excerpt);
      if (category !== 'supersedes' && category !== 'superseded') continue;
    }
    const last = after && step(after);
    const previous = before && step(before);
    if (
      supporting.length !== 2 ||
      !last?.replaces ||
      !previous ||
      last.replaces.id !== previous.source.loc.line_id ||
      previous.written >= last.written ||
      last.source.loc.vault !== previous.source.loc.vault
    ) {
      incomplete = true;
      continue;
    }
    // The host places an import or instant by graph entry. Its stamp can
    // name a different day. Both must fall within the covered period.
    if (!window.place(last.written)) continue;
    const { vault, note, checksum } = previous.source.loc;
    const seen = new Set([last.source.loc.line_id, previous.source.loc.line_id]);
    let newer = last;
    let current = previous;
    while (current.replaces) {
      const { title, id } = current.replaces;
      if (current.written < window.from) break;
      if (title !== last.replaces.title || seen.has(id)) {
        incomplete = true;
        break;
      }
      seen.add(id);
      const target = { vault, note, checksum, line_id: id };
      const loc = withSpan.get(keyOf(target)) ?? target;
      const line = read(loc);
      const earlier = line && step({ loc, ...line, contrary: false });
      if (!earlier || earlier.written >= current.written) {
        incomplete = true;
        break;
      }
      if (earlier.written < window.from) break;
      if (earlier.words === newer.words && earlier.words !== current.words) {
        const steps = [earlier, current, newer];
        const lines = steps.map((s) => s.source);
        const keys = lines.map((s) => keyOf(s.loc));
        if (keys.some((key) => objections.get(key) === null)) break;
        const contrary = new Map<string, Citation>();
        for (const key of keys) {
          for (const line of objections.get(key) ?? []) contrary.set(keyOf(line.loc), line);
        }
        chains.set(JSON.stringify(keys), { steps, sources: [...lines, ...contrary.values()] });
      }
      newer = current;
      current = earlier;
    }
  }
  return { chains, incomplete, checked: reports.length > 0 };
}
