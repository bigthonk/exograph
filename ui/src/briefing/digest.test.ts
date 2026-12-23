import { describe, expect, it } from 'vitest';

import type { ObsLine, ReviewItem } from '../api/generated';
import { buildDigest, driftOf, isPinned, isSeen, markOf, type Digest } from './digest';
import { loadProject, type Loaded } from './load';
import { EMPTY, togglePin, toggleSeen, type Memory } from './memory';
import { DESK, LINE, PROJECT, REFUNDS, SHIPPING, VAULT, WINDOW, harborClient } from './testing';

const WHOLE = { vault: VAULT, folder: null };
const ANCHOR = 'code://example.test/harbor/labels/src/print.rs#print_label';

async function digestOf(
  scope: { vault: string; folder: string | null } = PROJECT,
  memory: Memory = EMPTY,
  change: (loaded: Loaded) => Loaded = (l) => l,
): Promise<Digest> {
  return buildDigest(change(await loadProject(harborClient(), scope)), WINDOW, memory);
}

const ids = (digest: Digest, group: keyof Digest['groups']) =>
  digest.groups[group].map((item) => item.line);

/** Changes one line of a loaded note. */
function withLine(
  loaded: Loaded,
  note: string,
  id: string,
  change: (line: ObsLine) => ObsLine,
): Loaded {
  return {
    ...loaded,
    notes: loaded.notes.map((n) =>
      n.path !== note
        ? n
        : { ...n, lines: n.lines.map((l) => (l.loc.line_id === id ? change(l) : l)) },
    ),
  };
}

describe('the briefing of the Harbor decisions', () => {
  it('lists what the window holds by either time, newest first', async () => {
    const digest = await digestOf();
    expect(ids(digest, 'change')).toEqual([LINE.today, LINE.late, LINE.scheduled]);
    expect(digest.groups.change.map((item) => item.change?.kind)).toEqual([
      'effective',
      'late',
      'scheduled',
    ]);
    expect(digest.gaps).toEqual([]);
    expect(digest.incomplete).toEqual({
      change: false,
      inference: false,
      question: false,
      stale: false,
    });
    expect(digest.notes).toEqual({ listed: 2, read: 2 });
  });

  it('shows the late correction with what it replaces, and not the replaced line alone', async () => {
    const digest = await digestOf();
    const late = digest.groups.change.find((item) => item.line === LINE.late);
    expect(late).toMatchObject({
      title: 'Harbor refunds',
      note: REFUNDS,
      words: 'The Harbor refund limit is 80 euros; replaces [[Harbor refunds#^0ca6a6b41913]]',
      category: 'supersedes',
      provenance: 'stated',
      fresh: true,
      replacesUnread: undefined,
    });
    expect(late?.replaces).toEqual([
      {
        note: REFUNDS,
        line: LINE.first,
        category: 'decision',
        words: 'The Harbor refund limit is 50 euros',
        applies: 'from 2026-02-02 until 2026-02-16',
        still: false,
      },
    ]);
    expect(late?.standing).toMatchObject({ state: 'current' });
    expect(ids(digest, 'change')).not.toContain(LINE.first);
  });

  it('counts a line with no stamp as not placed, and neither lists nor drops it', async () => {
    const digest = await digestOf();
    expect(digest.unplaced.map((item) => item.line)).toEqual([LINE.unstamped]);
    expect(digest.unplaced[0]?.record?.written).toBeUndefined();
    // Written down on 5 February with no effective date: old, and placed.
    expect(digest.unplaced.map((item) => item.line)).not.toContain(LINE.undated);
    expect(ids(digest, 'change')).not.toContain(LINE.undated);
  });

  it('keeps the review queue to the project', async () => {
    const digest = await digestOf();
    expect(ids(digest, 'inference')).toEqual([LINE.inference]);
    const [inference] = digest.groups.inference;
    expect(inference).toMatchObject({
      words: 'Saturday parcels need a second driver',
      provenance: 'inferred',
      reason: 'unreviewed #inferred',
      fresh: true,
    });
    expect(inference?.record?.author.actor).toBe('agent:scout');
    const whole = await digestOf(WHOLE);
    expect(ids(whole, 'inference')).toEqual([LINE.inference, LINE.deskHunch]);
  });

  it('lists the open question and the dispute, with the line disputed', async () => {
    const digest = await digestOf();
    expect(ids(digest, 'question')).toEqual([LINE.question, LINE.contradiction]);
    const dispute = digest.groups.question[1];
    expect(dispute?.category).toBe('contradiction');
    expect(dispute?.disputes).toEqual([
      {
        note: REFUNDS,
        line: LINE.unstamped,
        category: 'decision',
        words: 'The Harbor courier is Swift',
        applies: 'from 2026-02-02',
        still: true,
      },
    ]);
  });

  it('closes a question or a dispute once a line replaces what it is about', async () => {
    const by = { vault: VAULT, note: SHIPPING, checksum: 'sha256:0', line_id: 'ffffffffffff' };
    const answered = await digestOf(PROJECT, EMPTY, (loaded) =>
      withLine(loaded, SHIPPING, LINE.question, (l) => ({ ...l, superseded_by: [by] })),
    );
    expect(ids(answered, 'question')).toEqual([LINE.contradiction]);
    const settled = await digestOf(PROJECT, EMPTY, (loaded) =>
      withLine(loaded, REFUNDS, LINE.unstamped, (l) => ({ ...l, superseded_by: [by] })),
    );
    expect(ids(settled, 'question')).toEqual([LINE.question]);
  });

  it('keeps a dispute open when the line it disputes was not read', async () => {
    const digest = await digestOf(PROJECT, EMPTY, (loaded) => ({
      ...loaded,
      notes: loaded.notes.filter((n) => n.path !== REFUNDS),
    }));
    const dispute = digest.groups.question.find((item) => item.line === LINE.contradiction);
    expect(dispute?.disputes).toEqual([]);
  });

  it('lists a line that cites a source that is not there', async () => {
    const digest = await digestOf();
    expect(ids(digest, 'stale')).toEqual([LINE.missingSource]);
    expect(digest.groups.stale[0]).toMatchObject({
      words: 'Harbor prints its labels from the price list',
      missingSources: ['Harbor price list'],
      drift: undefined,
    });
  });

  it('lists a drifted anchor from the review queue, once for a line with both', async () => {
    const drifted: ReviewItem = {
      kind: 'drift',
      vault: VAULT,
      note: SHIPPING,
      line_id: LINE.missingSource,
      // As the server words it: each drifted anchor, `<drift> <anchor>`, joined by `; `.
      reason: `changed ${ANCHOR}@1a2b3c4; gone ${ANCHOR}@5d6e7f8`,
      text: '- [decision] Harbor prints its labels from the price list #stated',
      provenance: 'stated',
    };
    const elsewhere: ReviewItem = { ...drifted, note: 'ops/other.md', line_id: 'aaaaaaaaaaaa' };
    const digest = await digestOf(PROJECT, EMPTY, (loaded) => ({
      ...loaded,
      review: { ...loaded.review, drift: [drifted] },
    }));
    expect(ids(digest, 'stale')).toEqual([LINE.missingSource]);
    // The worst of its anchors' drifts, and the queue's own words beside it.
    expect(digest.groups.stale[0]).toMatchObject({
      drift: 'gone',
      reason: drifted.reason,
      missingSources: ['Harbor price list'],
    });
    expect(driftOf(`changed ${ANCHOR}@1a2b3c4`)).toBe('changed');
    expect(driftOf(`unresolved ${ANCHOR}@1a2b3c4; changed ${ANCHOR}@5d6e7f8`)).toBe('changed');
    expect(driftOf('a reason worded some other way')).toBeUndefined();
    // The same line twice in the queue (identical lines share an id) is one item.
    const twice = await digestOf(PROJECT, EMPTY, (loaded) => ({
      ...loaded,
      review: {
        inference: [...loaded.review.inference, ...loaded.review.inference],
        drift: [drifted, drifted],
      },
    }));
    expect(ids(twice, 'stale')).toEqual([LINE.missingSource]);
    expect(ids(twice, 'inference')).toEqual([LINE.inference]);
    // An item of the queue whose note was not read keeps the queue's own text.
    const unread = await digestOf(WHOLE, EMPTY, (loaded) => ({
      ...loaded,
      review: { ...loaded.review, drift: [elsewhere] },
    }));
    expect(unread.groups.stale.find((item) => item.line === 'aaaaaaaaaaaa')).toMatchObject({
      words: 'Harbor prints its labels from the price list',
      record: undefined,
      standing: undefined,
      drift: 'gone',
    });
  });

  it('does not list a replaced or ended line as stale or open', async () => {
    const by = { vault: VAULT, note: SHIPPING, checksum: 'sha256:0', line_id: 'ffffffffffff' };
    const replaced = await digestOf(PROJECT, EMPTY, (loaded) =>
      withLine(loaded, SHIPPING, LINE.missingSource, (l) => ({ ...l, superseded_by: [by] })),
    );
    expect(ids(replaced, 'stale')).toEqual([]);
    const ended = await digestOf(PROJECT, EMPTY, (loaded) =>
      withLine(loaded, SHIPPING, LINE.question, (l) => ({
        ...l,
        valid: { from: '2026-03-10', to: '2026-03-11' },
      })),
    );
    expect(ids(ended, 'question')).toEqual([LINE.contradiction]);
  });

  it('lists a new decision of the whole vault that the folder leaves out', async () => {
    const whole = await digestOf(WHOLE);
    const desk = whole.groups.change.find((item) => item.line === LINE.desk);
    expect(desk?.change).toEqual({
      kind: 'new',
      text: 'New: in effect since 2026-03-10. It was written down on 2026-03-10.',
      phase: 'current',
    });
    expect(ids(await digestOf(), 'change')).not.toContain(LINE.desk);
  });

  it('says that a replacement points outside what was read', async () => {
    const digest = await digestOf(PROJECT, EMPTY, (loaded) => ({
      ...loaded,
      notes: loaded.notes.map((n) =>
        n.path !== REFUNDS
          ? n
          : { ...n, lines: n.lines.filter((l) => l.loc.line_id !== LINE.first) },
      ),
    }));
    const late = digest.groups.change.find((item) => item.line === LINE.late);
    expect(late?.replaces).toEqual([]);
    expect(late?.replacesUnread).toBe('unread');
  });
});

describe('a decision replaced from outside the project', () => {
  // Yesterday a note in another folder replaced the labels decision of `decisions`.
  const by = { vault: VAULT, note: 'ops/labels.md', checksum: 'sha256:0', line_id: 'eeeeeeeeeeee' };
  const replacedFromOutside = (loaded: Loaded) =>
    withLine(loaded, SHIPPING, LINE.missingSource, (l) => ({
      ...l,
      valid: { from: l.valid?.from ?? '2026-02-02', to: '2026-03-10' },
      superseded_by: [by],
    }));

  it('lists the decision as replaced, with the line that replaces it', async () => {
    const digest = await digestOf(PROJECT, EMPTY, replacedFromOutside);
    const item = digest.groups.change.find((i) => i.line === LINE.missingSource);
    expect(item?.change).toMatchObject({ kind: 'replaced', phase: 'ended' });
    expect(item?.replacedBy).toEqual([
      { vault: VAULT, note: 'ops/labels.md', line: 'eeeeeeeeeeee' },
    ]);
    // It is not also stale evidence: a replaced line's missing source needs no look.
    expect(ids(digest, 'stale')).toEqual([]);
  });

  it('says replaced, with the link, also when the line was written down in the window', async () => {
    // Written down and in effect on the 10th, replaced from outside on the 11th: the
    // window holds it by write time, and "new" would be false of it.
    const digest = await digestOf(PROJECT, EMPTY, (loaded) =>
      withLine(loaded, SHIPPING, LINE.scheduled, (l) => ({
        ...l,
        valid: { from: '2026-03-10', to: '2026-03-11' },
        superseded_by: [by],
      })),
    );
    const item = digest.groups.change.find((i) => i.line === LINE.scheduled);
    expect(item?.change).toMatchObject({ kind: 'replaced', phase: 'ended' });
    expect(item?.change?.text).toBe(
      'It stopped applying on 2026-03-11, and a line replaces it. That line is not among the changes listed here. It was written down on 2026-03-10.',
    );
    expect(item?.replacedBy).toHaveLength(1);
  });

  it('names every line of a chain of replacements under its last line', async () => {
    // The 50 euro line was replaced by the 80 euro line; here that one is replaced in its
    // turn by the Quay line (stood in for a third limit), all three in one long window.
    const third = { vault: VAULT, note: SHIPPING, checksum: 'sha256:0', line_id: LINE.scheduled };
    const loaded = withLine(
      await loadProject(harborClient(), PROJECT),
      REFUNDS,
      LINE.late,
      (l) => ({
        ...l,
        valid: { from: '2026-02-16', to: '2026-03-10' },
        superseded_by: [third],
      }),
    );
    const digest = buildDigest(loaded, { since: '2026-02-01', today: '2026-03-11' }, EMPTY);
    expect(ids(digest, 'change')).not.toContain(LINE.first);
    expect(ids(digest, 'change')).not.toContain(LINE.late);
    const last = digest.groups.change.find((i) => i.line === LINE.scheduled);
    expect(last?.replaces.map((o) => o.line)).toEqual([LINE.late, LINE.first]);
  });

  it('does not follow a chain past a line that is old news', async () => {
    // The same chain on 1 April, in a window from 11 March: the Quay line takes effect,
    // the 80 euro line it replaces ended before the window, and the 50 euro line that one
    // replaced long ago is not brought along.
    const third = { vault: VAULT, note: SHIPPING, checksum: 'sha256:0', line_id: LINE.scheduled };
    const loaded = withLine(
      await loadProject(harborClient(), PROJECT),
      REFUNDS,
      LINE.late,
      (l) => ({
        ...l,
        valid: { from: '2026-02-16', to: '2026-03-10' },
        superseded_by: [third],
      }),
    );
    const digest = buildDigest(loaded, { since: '2026-03-11', today: '2026-04-01' }, EMPTY);
    expect(ids(digest, 'change')).not.toContain(LINE.late);
    const last = digest.groups.change.find((i) => i.line === LINE.scheduled);
    expect(last?.change?.kind).toBe('effective');
    expect(last?.replaces.map((o) => o.line)).toEqual([LINE.late]);
  });

  it('keeps the card of a line that still applies, when its replacement starts later', async () => {
    // Written down and in effect on the 10th; the Quay line, written down the same day,
    // replaces it from 1 April. Until then it is the decision in force.
    const quay = { vault: VAULT, note: SHIPPING, checksum: 'sha256:0', line_id: LINE.scheduled };
    const digest = await digestOf(WHOLE, EMPTY, (loaded) =>
      withLine(loaded, DESK, LINE.desk, (l) => ({
        ...l,
        valid: { from: '2026-03-10', to: '2026-04-01' },
        superseded_by: [quay],
      })),
    );
    const desk = digest.groups.change.find((i) => i.line === LINE.desk);
    expect(desk?.change).toMatchObject({ kind: 'new', phase: 'current' });
    expect(desk?.replacedBy).toEqual([{ vault: VAULT, note: SHIPPING, line: LINE.scheduled }]);
    const later = digest.groups.change.find((i) => i.line === LINE.scheduled);
    expect(later?.change?.kind).toBe('scheduled');
    expect(later?.replaces.map((o) => [o.line, o.still])).toEqual([[LINE.desk, true]]);
  });

  it('ends a line at the start of its replacement, when its own end is later', async () => {
    // The server keeps a line's own end: `@effective[2026-03-10, 2026-04-01)`, replaced
    // by the Saturdays line from the 11th, is answered as applying until 1 April. It
    // stopped applying on the 11th, so it has no card saying "new": the line that
    // replaced it names it, struck out.
    const saturdays = { vault: VAULT, note: SHIPPING, checksum: 'sha256:0', line_id: LINE.today };
    const digest = await digestOf(WHOLE, EMPTY, (loaded) =>
      withLine(loaded, DESK, LINE.desk, (l) => ({
        ...l,
        valid: { from: '2026-03-10', to: '2026-04-01' },
        superseded_by: [saturdays],
      })),
    );
    expect(ids(digest, 'change')).not.toContain(LINE.desk);
    const told = digest.groups.change.find((i) => i.line === LINE.today);
    expect(told?.replaces.map((o) => [o.line, o.still, o.applies])).toEqual([
      [LINE.desk, false, 'from 2026-03-10 until 2026-03-11'],
    ]);
    // With a replacement that was not read. `withLine` changes the record and not the
    // text, which has no end of its own, so 1 April is read as the day that replacement
    // starts: the line applies until then. (With an end of its own, see "says that the
    // replacing line was not read".)
    const outside = await digestOf(WHOLE, EMPTY, (loaded) =>
      withLine(loaded, DESK, LINE.desk, (l) => ({
        ...l,
        valid: { from: '2026-03-10', to: '2026-04-01' },
        superseded_by: [by],
      })),
    );
    const kept = outside.groups.change.find((i) => i.line === LINE.desk);
    expect(kept?.change).toMatchObject({ kind: 'new', phase: 'current' });
    expect(kept?.replacedBy).toHaveLength(1);
  });

  it("ends the lines of the evaluation root where the server's dates alone would not", async () => {
    // As the server answers them (see LINE in testing.ts), in a window from 1 February.
    const digest = buildDigest(
      await loadProject(harborClient(), WHOLE),
      { since: '2026-02-01', today: '2026-03-11' },
      EMPTY,
    );
    // The phone fact says "until 1 March" and was replaced from 10 February: the line
    // that replaced it gives the day it stopped applying.
    const six = digest.groups.change.find((i) => i.line === LINE.phoneSix);
    expect(six?.replaces.map((o) => [o.line, o.still, o.applies])).toEqual([
      [LINE.phoneFive, false, 'from 2026-02-02 until 2026-02-10'],
    ]);
    // The closing hour says "until 1 April", and the line that replaces it gives no date:
    // it is replaced all the same (the card's own sentence says so), so it has no card
    // saying "added late", and no day is claimed for its end.
    expect(ids(digest, 'change')).not.toContain(LINE.closesSix);
    const seven = digest.groups.change.find((i) => i.line === LINE.closesSeven);
    expect(seven?.change?.kind).toBe('recorded');
    expect(seven?.replaces.map((o) => [o.line, o.still, o.applies])).toEqual([
      [LINE.closesSix, false, 'from 2026-02-02'],
    ]);
    // In the 9 to 11 March window both pairs are old news.
    const march = await digestOf(WHOLE);
    for (const id of [LINE.phoneSix, LINE.closesSix, LINE.closesSeven]) {
      expect(ids(march, 'change')).not.toContain(id);
    }
    expect(march.unplaced.map((i) => i.line)).not.toContain(LINE.closesSeven);
  });

  it('says so when a line is replaced and no date says from when', async () => {
    // The closing hour on 12 February, before the line that replaces it was written
    // down: that line was read, gives no date, and is not a change of this window.
    const digest = buildDigest(
      await loadProject(harborClient(), WHOLE),
      { since: '2026-02-01', today: '2026-02-12' },
      EMPTY,
    );
    const item = digest.groups.change.find((i) => i.line === LINE.closesSix);
    expect(item?.change).toEqual({
      kind: 'replaced',
      phase: 'ended',
      text: 'A line replaces it, and no date says from when. That line is not among the changes listed here. It was written down on 2026-02-05.',
    });
    expect(item?.standing?.state).toBe('replaced');
    expect(item?.replacedBy).toEqual([{ vault: VAULT, note: DESK, line: LINE.closesSeven }]);
  });

  it('says that the replacing line was not read, when that is why no day is known', async () => {
    // The closing hour again ("until 1 April"), replaced this time by a line of a note
    // that was not read. A date may say from when, and until then the line may still
    // apply: the card says what it does not know.
    const loaded = withLine(
      await loadProject(harborClient(), WHOLE),
      DESK,
      LINE.closesSix,
      (l) => ({
        ...l,
        superseded_by: [by],
      }),
    );
    const digest = buildDigest(loaded, { since: '2026-02-01', today: '2026-03-11' }, EMPTY);
    const item = digest.groups.change.find((i) => i.line === LINE.closesSix);
    expect(item?.change).toEqual({
      kind: 'replaced',
      phase: 'ended',
      text: 'A line replaces it. That line was not read here, so the briefing cannot say from which day; until then this line may still apply. It was written down on 2026-02-05.',
    });
    expect(item?.replacedBy).toHaveLength(1);
  });

  it('does not go back through a line that still applies: its own card names what it replaced', async () => {
    // Labels decision -> desk decision (from the 10th, until the Quay line replaces it on
    // 1 April) -> Quay line. The desk decision keeps its card and names the labels
    // decision; the Quay card names the desk decision only.
    const desk = { vault: VAULT, note: DESK, checksum: 'sha256:0', line_id: LINE.desk };
    const quay = { vault: VAULT, note: SHIPPING, checksum: 'sha256:0', line_id: LINE.scheduled };
    const digest = await digestOf(WHOLE, EMPTY, (loaded) =>
      withLine(
        withLine(loaded, DESK, LINE.desk, (l) => ({
          ...l,
          valid: { from: '2026-03-10', to: '2026-04-01' },
          superseded_by: [quay],
        })),
        SHIPPING,
        LINE.missingSource,
        (l) => ({
          ...l,
          valid: { from: l.valid?.from ?? '2026-02-20', to: '2026-03-10' },
          superseded_by: [desk],
        }),
      ),
    );
    expect(ids(digest, 'change')).not.toContain(LINE.missingSource);
    const middle = digest.groups.change.find((i) => i.line === LINE.desk);
    expect(middle?.replaces.map((o) => [o.line, o.still])).toEqual([[LINE.missingSource, false]]);
    const last = digest.groups.change.find((i) => i.line === LINE.scheduled);
    expect(last?.replaces.map((o) => [o.line, o.still])).toEqual([[LINE.desk, true]]);
  });

  it('tells a replaced line with no end under its replacement, as before', async () => {
    // No date says when the desk decision ended, and none when the line that replaces it
    // starts: nothing says it still applies, so the replacement tells it.
    const quay = { vault: VAULT, note: SHIPPING, checksum: 'sha256:0', line_id: LINE.scheduled };
    const digest = await digestOf(WHOLE, EMPTY, (loaded) =>
      withLine(
        withLine(loaded, DESK, LINE.desk, (l) => ({ ...l, superseded_by: [quay] })),
        SHIPPING,
        LINE.scheduled,
        (l) => Object.fromEntries(Object.entries(l).filter(([k]) => k !== 'valid')) as ObsLine,
      ),
    );
    expect(ids(digest, 'change')).not.toContain(LINE.desk);
    const by = digest.groups.change.find((i) => i.line === LINE.scheduled);
    expect(by?.change?.kind).toBe('recorded');
    expect(by?.replaces.map((o) => [o.line, o.still])).toEqual([[LINE.desk, false]]);
  });

  it('tells it under its replacement instead, when that is listed', async () => {
    // The 50 euro line was replaced from 16 February by the late correction: in a window
    // that holds both, only the correction is listed, and it names what it replaces.
    const digest = buildDigest(
      await loadProject(harborClient(), PROJECT),
      { since: '2026-02-10', today: '2026-03-11' },
      EMPTY,
    );
    expect(ids(digest, 'change')).not.toContain(LINE.first);
    const late = digest.groups.change.find((i) => i.line === LINE.late);
    expect(late?.replaces.map((o) => o.line)).toEqual([LINE.first]);
  });
});

describe('a partial reading', () => {
  it('marks the groups a gap can leave short, and only those', async () => {
    const unread = await digestOf(PROJECT, EMPTY, (loaded) => ({
      ...loaded,
      gaps: [{ kind: 'unread', count: 4, watched: 2 }],
    }));
    expect(unread.incomplete).toEqual({
      change: true,
      inference: false,
      question: true,
      stale: true,
    });
    const plain = await digestOf(PROJECT, EMPTY, (loaded) => ({
      ...loaded,
      gaps: [{ kind: 'unread', count: 4, watched: 0 }],
    }));
    expect(plain.incomplete).toEqual({
      change: false,
      inference: false,
      question: false,
      stale: true,
    });
    const queue = await digestOf(PROJECT, EMPTY, (loaded) => ({
      ...loaded,
      gaps: [
        { kind: 'queue', queue: 'inference', read: 200, total: 900 },
        { kind: 'cut', what: 'drift' },
      ],
    }));
    expect(queue.incomplete).toEqual({
      change: false,
      inference: true,
      question: false,
      stale: true,
    });
  });
});

describe('pins and seen marks', () => {
  const late = { note: REFUNDS, line: LINE.late };

  it('shows a pinned line as it is now', async () => {
    const digest = await digestOf(PROJECT, togglePin(EMPTY, VAULT, late));
    expect(digest.pins).toHaveLength(1);
    expect(digest.pins[0]).toMatchObject({ state: 'shown', ref: late, grouped: true });
    expect(digest.pinsElsewhere).toBe(0);
  });

  it('shows a pin as the group that lists its line shows it', async () => {
    let memory = togglePin(EMPTY, VAULT, late);
    memory = togglePin(memory, VAULT, { note: SHIPPING, line: LINE.question });
    memory = togglePin(memory, VAULT, { note: SHIPPING, line: LINE.inference });
    memory = togglePin(memory, VAULT, { note: REFUNDS, line: LINE.undated });
    const digest = await digestOf(PROJECT, memory);
    const shown = digest.pins.flatMap((pin) => (pin.state === 'shown' ? [pin] : []));
    expect(shown.map((pin) => [pin.item.group, pin.grouped])).toEqual([
      ['change', true],
      ['question', true],
      ['inference', true],
      // The supplier line is in no group: the pin shows the line by itself.
      ['change', false],
    ]);
    // The late correction keeps its kind, and the inference the queue's reason.
    expect(shown[0]?.item.change?.kind).toBe('late');
    expect(shown[2]?.item.reason).toBe('unreviewed #inferred');
    expect(shown[3]?.item.change).toBeUndefined();
  });

  it('says what became of a pin it cannot show', async () => {
    let memory = togglePin(EMPTY, VAULT, { note: REFUNDS, line: '000000000000' });
    memory = togglePin(memory, VAULT, { note: 'decisions/removed.md', line: 'aaaaaaaaaaaa' });
    memory = togglePin(memory, VAULT, { note: DESK, line: LINE.desk });
    const digest = await digestOf(PROJECT, memory);
    expect(digest.pins).toEqual([
      { state: 'changed', ref: { note: REFUNDS, line: '000000000000' }, title: 'Harbor refunds' },
      { state: 'gone', ref: { note: 'decisions/removed.md', line: 'aaaaaaaaaaaa' } },
    ]);
    // The desk's pin is in another folder of the vault.
    expect(digest.pinsElsewhere).toBe(1);
    const unread = await digestOf(PROJECT, memory, (loaded) => ({
      ...loaded,
      notes: loaded.notes.filter((n) => n.path !== REFUNDS),
    }));
    expect(unread.pins[0]).toEqual({
      state: 'unread',
      ref: { note: REFUNDS, line: '000000000000' },
    });
  });

  it('does not call a pin gone or changed on a reading that stopped early', async () => {
    let memory = togglePin(EMPTY, VAULT, { note: REFUNDS, line: '000000000000' });
    memory = togglePin(memory, VAULT, { note: 'decisions/unlisted.md', line: 'aaaaaaaaaaaa' });
    // The note was read in part: the line may be further down.
    const part = await digestOf(PROJECT, memory, (loaded) => ({
      ...loaded,
      gaps: [{ kind: 'note', note: REFUNDS, title: 'Harbor refunds' }],
    }));
    expect(part.pins.map((pin) => pin.state)).toEqual(['unread', 'gone']);
    expect(part.notes).toEqual({ listed: 2, read: 1 });
    const cut = await digestOf(PROJECT, memory, (loaded) => ({
      ...loaded,
      gaps: [{ kind: 'cut', what: 'note', note: REFUNDS }],
    }));
    expect(cut.pins.map((pin) => pin.state)).toEqual(['unread', 'gone']);
    // The list of notes stopped early: the note may be further down.
    const short = await digestOf(PROJECT, memory, (loaded) => ({
      ...loaded,
      gaps: [{ kind: 'listing', listed: 2, total: 9 }],
    }));
    expect(short.pins.map((pin) => pin.state)).toEqual(['changed', 'unread']);
  });

  it('knows what a person pinned and marked as seen', async () => {
    const digest = await digestOf();
    const [item] = digest.groups.change.filter((i) => i.line === LINE.late);
    if (!item) throw new Error('no late item');
    expect(isPinned(EMPTY, item)).toBe(false);
    expect(isPinned(togglePin(EMPTY, VAULT, late), item)).toBe(true);
    expect(markOf(item)).toBe('change:current');
    expect(isSeen(toggleSeen(EMPTY, VAULT, markOf(item), late), item)).toBe(true);
    // Seen as stale evidence is not seen as a change.
    expect(isSeen(toggleSeen(EMPTY, VAULT, 'stale', late), item)).toBe(false);
  });

  it('keeps a seen mark while only the window moves', async () => {
    // A decision stamped on the 11th that has applied since the 10th. On the 11th, in a
    // window from the 9th, it is "new". On the 12th the window starts on the 11th, and the
    // same line is "added late" to it.
    const desk = { note: DESK, line: LINE.desk };
    const stamped = (loaded: Loaded) =>
      withLine(loaded, DESK, LINE.desk, (l) => ({
        ...l,
        written: '2026-03-11',
        valid: { from: '2026-03-10' },
      }));
    const loaded = stamped(await loadProject(harborClient(), WHOLE));
    const at = (since: string, today: string, memory: Memory) =>
      buildDigest(loaded, { since, today }, memory).groups.change.find(
        (item) => item.line === LINE.desk,
      );
    const first = at('2026-03-09', '2026-03-11', EMPTY);
    if (!first) throw new Error('no desk item');
    expect(first.change?.kind).toBe('new');
    const memory = toggleSeen(EMPTY, VAULT, markOf(first), desk);
    const next = at('2026-03-11', '2026-03-12', memory);
    expect(next?.change?.kind).toBe('late');
    expect(next && isSeen(memory, next)).toBe(true);
    // And with a hosted server's margin, a window from the 10th: "new" again, still seen.
    const wider = at('2026-03-10', '2026-03-12', memory);
    expect(wider && isSeen(memory, wider)).toBe(true);
  });

  it('shows a change again when the line itself moves on', async () => {
    // On 11 March the Quay warehouse "starts later", and Alice marks it as seen.
    const quay = { note: SHIPPING, line: LINE.scheduled };
    const march = await digestOf();
    const before = march.groups.change.find((item) => item.line === LINE.scheduled);
    if (!before) throw new Error('no scheduled item');
    expect(before.change?.kind).toBe('scheduled');
    const memory = toggleSeen(EMPTY, VAULT, markOf(before), quay);
    expect(isSeen(memory, before)).toBe(true);
    // On 1 April it is in effect: that is news, and the mark does not hide it.
    const april = buildDigest(
      await loadProject(harborClient(), PROJECT),
      { since: '2026-03-30', today: '2026-04-01' },
      memory,
    );
    const after = april.groups.change.find((item) => item.line === LINE.scheduled);
    expect(after?.change?.kind).toBe('effective');
    expect(after && isSeen(memory, after)).toBe(false);
  });
});
