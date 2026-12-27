import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router';
import { describe, expect, it, vi } from 'vitest';

import type { ReadResult } from '../../api/generated';
import { ReflectionCards, reflect } from '.';
import { OrchardExample } from './example/OrchardExample';
import { ORCHARD_READS } from './example/orchard';
import { TODAY, made, noteLoc, text, type Made } from './testing';

const A = 'aaaaaaaaaaaa';
const B = 'bbbbbbbbbbbb';
const C = 'cccccccccccc';

function show(reads: readonly ReadResult[], viewer?: string) {
  return render(
    <MemoryRouter>
      <ReflectionCards
        reflections={reflect({ reads, today: TODAY })}
        {...(viewer ? { viewer } : {})}
      />
    </MemoryRouter>,
  );
}
const showLines = (lines: readonly Made[], viewer?: string) =>
  show(made({ 'yard.md': lines }), viewer);

function showOrchard() {
  return render(
    <MemoryRouter>
      <OrchardExample />
    </MemoryRouter>,
  );
}

const card = (name: RegExp) => within(screen.getByRole('article', { name }));

/** The value of a side's row: the sides are in the order they are read in. */
function fact(name: RegExp, term: string, side: number) {
  return card(name).getAllByText(term, { selector: 'dt' })[side]?.nextElementSibling?.textContent;
}

describe('the example', () => {
  it('has a section for each kind of card, in order', () => {
    showOrchard();
    expect(screen.getAllByRole('heading', { level: 2 }).map((h) => h.textContent)).toEqual([
      'Changes of position',
      'Predictions and outcomes',
      'Outcome not known',
      'Not shown as a change of position',
    ]);
    expect(screen.getAllByRole('article')).toHaveLength(10);
  });

  it('cites both sides of a reversal with author and dates', () => {
    showOrchard();
    const name = /^You revised what you stated: We water/;
    expect(card(name).getAllByText('ada')).toHaveLength(2);
    expect(fact(name, 'Effective', 0)).toMatch(/^2026-03-02 until 2026-05-04/);
    expect(fact(name, 'Known', 0)).toBe('written down 2026-03-02, by its stamp');
    expect(fact(name, 'Effective', 1)).toBe('from 2026-05-04, with no end');
    expect(fact(name, 'Observed', 1)).toBe('2026-05-03');
    expect(fact(name, 'Cites', 1)).toBe('Pump trial 2026-05-03, message 2');
    expect(card(name).getByRole('link', { name: 'Pump trial 2026-05-03' })).toHaveAttribute(
      'href',
      '/inspect?vault=team%2Forchard&note=Pump+trial+2026-05-03',
    );
    expect(card(name).getByRole('link', { name: /^Compare their dates/ })).toHaveAttribute(
      'href',
      '/atlas?vault=team%2Forchard&folder=plans&note=plans%2Forchard-plans.md&line=e1e7e0a45fcd&compare=e1e7e0a45fcd..a6366f0c659d',
    );
  });

  it('says that evidence came late', () => {
    showOrchard();
    card(/north slope/).getByText(
      'Late evidence: the later line holds from 2026-03-20 and was written down on 2026-06-25, 97 days later.',
    );
    // The qualification of the line is kept.
    card(/north slope/).getByText(
      'The north slope needs frost cover until April, at least below the wall',
    );
  });

  it('speaks for nobody whose line somebody else replaced, and shows the dispute', () => {
    showOrchard();
    const bees = card(/^ben replaced what you stated/);
    bees.getByText('This does not show that you changed your mind.');
    bees.getByText('Still disputed');
    bees.getByText('This line contradicts the later line.');
  });

  it('gives the recorded verdict of a partial and of an ambiguous prediction, as recorded', () => {
    showOrchard();
    const partly = card(/^Prediction: recorded as partly fulfilled/);
    partly.getByText('The September harvest fills 40 crates, if there is no hail');
    partly.getByText('It was written down 14 days after it was observed.');
    const unclear = card(/^Prediction: outcome recorded as unclear/);
    unclear.getByText('None: it names no day by which to judge it');
    unclear.getByText(/when to judge it is a matter of reading/);
  });

  it('leaves outcomes unknown when none is there, or none counts', () => {
    showOrchard();
    card(/outcome not known: The new shed/).getByText(
      'No outcome is among the lines read: its period starts on 2026-11-01.',
    );
    const market = card(/outcome not known: The August market/);
    market.getByText('Source unavailable');
    market.getByText('Not counted: nothing it is known to cite can be opened.');
    expect(market.queryByRole('link', { name: 'Market ledger 2026-08' })).toBeNull();
    card(/outcome not known: The road/).getByText('Not counted: its writer marked it as inferred.');
  });

  it('claims no change of mind from an agent’s inference', () => {
    showOrchard();
    const press = card(/no change of position shown: The cider press/);
    press.getByText(
      'An agent wrote the later line and marked it as inferred. That does not show that anybody changed their mind.',
    );
    expect(screen.queryByRole('article', { name: /revised.*cider press/ })).toBeNull();
  });

  it('is static: every link is reached by Tab in reading order, and nothing is asked', async () => {
    const fetched = vi.spyOn(globalThis, 'fetch');
    const stored = vi.spyOn(Storage.prototype, 'setItem');
    const { container } = showOrchard();
    const user = userEvent.setup();
    const links = screen.getAllByRole('link');
    expect(links.length).toBeGreaterThan(20);
    for (const link of links) {
      await user.tab();
      expect(link).toHaveFocus();
    }
    expect(screen.queryAllByRole('button')).toEqual([]);
    expect(container.innerHTML).not.toMatch(/animate-|transition/);
    expect(fetched).not.toHaveBeenCalled();
    expect(stored).not.toHaveBeenCalled();
  });

  it('gives each card and each way to the Inspector a name of its own', () => {
    showOrchard();
    const names = screen.getAllByRole('article').map((a) => {
      const id = a.getAttribute('aria-labelledby') ?? '';
      return document.getElementById(id)?.textContent;
    });
    expect(new Set(names).size).toBe(names.length);
    for (const link of screen.getAllByRole('link', { name: /^Open in the Inspector/ })) {
      expect(link.textContent).toMatch(/: .{10}/);
      expect(link.textContent).not.toContain('#^');
    }
  });
});

describe('what a retry measured', () => {
  const conditions = 'operation=note_append scope=team/yard revision=v2';
  const prediction = {
    id: A,
    text: text(`[prediction] Retrying adds a second line. ${conditions}`, '2026-06-01'),
  };
  const measured = (fields: string, target = A) => ({
    id: B,
    text: text(
      `[outcome] not fulfilled: retry left one copy. ${fields} for [[yard#^${target}]]`,
      '2026-07-02',
    ),
  });
  const open = /^Prediction: outcome not known: Retrying/;
  const counted = /^Prediction: recorded as not fulfilled: Retrying/;

  it('shows both sets of conditions and counts only the matching measurement', () => {
    showLines([
      prediction,
      measured(conditions),
      {
        id: C,
        text: text(
          `[outcome] fulfilled: retry made two files. operation=file_create scope=team/yard revision=v2 for [[yard#^${A}]]`,
          '2026-07-03',
        ),
      },
    ]);
    for (const side of [0, 1]) {
      expect(fact(counted, 'Operation', side)).toBe('note_append');
      expect(fact(counted, 'Scope', side)).toBe('team/yard');
      expect(fact(counted, 'Revision', side)).toBe('v2');
    }
    expect(fact(counted, 'Operation', 2)).toBe('file_create');
    card(counted).getByText('Not counted: different operation.');
  });

  it.each([
    ['operation', 'note_append', 'file_create'],
    ['scope', 'team/yard', 'team/Yard'],
    ['revision', 'v2', 'v20'],
  ])('leaves the prediction open on a different %s', (field, from, to) => {
    showLines([prediction, measured(conditions.replace(from, to))]);
    card(open).getByText(`Not counted: different ${field}.`);
    card(open).getByText('Not counted as an outcome');
  });

  it('leaves a missing condition unknown even when the link label and source name it', () => {
    showLines([
      prediction,
      measured(
        'operation=note_append scope=team/yard [[Test|revision=v2]] src:[[Log revision=v2 here]]',
      ),
    ]);
    expect(fact(open, 'Revision', 1)).toBe('Unknown');
    card(open).getByText('Not counted: some measurement conditions are unknown.');
  });

  it('keeps the provenance of a mismatched control explicit', () => {
    const wrong = measured(conditions.replace('note_append', 'file_create'));
    showLines([prediction, { ...wrong, text: wrong.text.replace('#stated', '#hunch') }]);
    card(open).getByText('Not counted: different operation. Its writer marked it as a hunch.');
  });

  it('does not match by topic or conditions when the referenced prediction is missing', () => {
    showLines([prediction, measured(conditions, C)]);
    card(open).getByText('No outcome is among the lines read.');
    screen.getByText('These outcome lines name no prediction among the lines read:');
  });

  it('keeps a backdated control visible until the matching correction is recorded', () => {
    const wrong = measured(conditions.replace('note_append', 'file_create'));
    const fix = (stamp: string) => ({
      id: C,
      text: text(
        `[supersedes] not fulfilled: one line. ${conditions}, replaces [[yard#^${B}]]`,
        '2026-07-03',
        '#stated',
        stamp,
      ),
    });
    const before = showLines([prediction, wrong, fix('2026-10-21')]);
    screen.getByText(`Outcome recording cutoff: ${TODAY} (inclusive).`);
    card(open).getByText('Not counted: different operation.');
    before.unmount();
    showLines([prediction, wrong, fix(TODAY)]);
    expect(fact(counted, 'Operation', 1)).toBe('note_append');
    expect(card(counted).queryByText('file_create')).toBeNull();
  });

  it('compares the correction itself and does not borrow the old measurement', () => {
    const correction = {
      id: C,
      text: text(
        `[supersedes] fulfilled: two files. operation=file_create scope=team/yard revision=v3, replaces [[yard#^${B}]]`,
        '2026-07-05',
      ),
    };
    showLines([prediction, measured(conditions), correction]);
    card(open).getByText('Not counted: different operation, revision.');
    expect(fact(open, 'Revision', 1)).toBe('v3');
  });
});

describe('the words of a card', () => {
  const before = { id: A, text: text('[decision] Paint it red', '2026-01-02') };
  const after = (more: Partial<Made> = {}) => ({
    id: B,
    text: text(`[supersedes] Paint it blue, replaces [[yard#^${A}]]`, '2026-02-02'),
    ...more,
  });

  it('names the persons when the viewer is somebody else', () => {
    showLines([before, after()]);
    card(/^ada revised what they stated: Paint it red/);
  });

  it('says of a third person, too, that no change of mind is shown', () => {
    showLines([before, after({ by: 'person:ben' })], 'person:cy');
    card(/^ben replaced what ada stated/).getByText(
      'This does not show that ada changed their mind.',
    );
  });

  it('names nobody when an agent wrote a line', () => {
    showLines([before, after({ by: 'agent:scout' })], 'person:ada');
    card(/^The recorded position changed/).getByText(/does not show whose mind changed/);
  });

  it('says that a change is still to come, that it was replaced since, and that two compete', () => {
    const coming = text(
      `[supersedes] @effective:2027-01-01 Paint it blue, replaces [[yard#^${A}]]`,
      '2026-02-02',
    );
    const { unmount } = showLines([before, after({ text: coming })]);
    screen.getByText('The later line: Not current yet. It starts on 2027-01-01.');
    unmount();
    const third = (at: string) => ({
      id: C,
      text: text(`[supersedes] Paint it green, replaces [[yard#^${at}]]`, '2026-03-02'),
    });
    const second = showLines([before, after(), third(B)]);
    screen.getByText(/^The later line: Replaced on 2026-03-02/);
    second.unmount();
    showLines([before, after(), third(A)]);
    expect(screen.getAllByText(/^Another line replaces the earlier one too/)).toHaveLength(2);
  });

  it('keeps a statement whose source was withdrawn, and says what cannot be checked', () => {
    const gone = { sources: [{ target: 'Log', resolved: false }] };
    showLines([before, after({ record: gone })]);
    screen.getByText(/^The later line cites Log, which is not in the vault for you to read/);
  });

  it('says what is unknown of a line without dates, evidence or text', () => {
    const bare = after({
      text: `[supersedes] Paint it blue, replaces [[yard#^${A}]] #stated`,
    });
    const reads = made({ 'yard.md': [before, bare] });
    const [read] = reads;
    if (!read) throw new Error('no read');
    const { unmount } = show(reads);
    const name = /^ada revised/;
    expect(fact(name, 'Effective', 1)).toMatch(/^Unknown/);
    expect(fact(name, 'Observed', 1)).toMatch(/^Unknown/);
    expect(fact(name, 'Known', 1)).toMatch(/^Unknown/);
    expect(fact(name, 'Cites', 1)).toBe('No source and no code');
    unmount();
    show([{ ...read, text: '# yard\n', truncated: true }]);
    expect(screen.getAllByText('The text of this line was not read.')).toHaveLength(2);
    screen.getByText(/^Not read whole: team\/yard\/yard.md/);
  });

  it('names no section of another page, and each missing source once', () => {
    const sources = ['Log', 'Log', 'Diary', 'Ledger'].map((target) => ({
      target,
      resolved: false,
    }));
    const record = { sources, superseded_by: [noteLoc('other.md', C, 3)] };
    const { container } = showLines([before, after({ record })]);
    screen.getByText(/^The later line: A newer line replaces this one\. /);
    expect(container.textContent).not.toContain('see Replacement');
    screen.getByText(/^The later line cites Log, Diary and Ledger, which are not/);
  });

  it('names two changes of one line apart', () => {
    const other = {
      id: C,
      text: text(`[supersedes] Paint it green, replaces [[yard#^${A}]]`, '2026-03-02'),
    };
    showLines([before, after(), other]);
    screen.getByRole('article', { name: /Paint it red, then Paint it blue$/ });
    screen.getByRole('link', { name: /^Compare .* Paint it red, then Paint it green$/ });
  });

  it('does not say that an outcome was observed, or that a prediction came first, unless a line does', () => {
    showLines([
      {
        id: A,
        text: '[prediction] @effective[2026-07-01,2026-08-01) Rain #stated (by:ada 2026-08-01) (unsourced - owner fiat, x) (2026-07-02)',
      },
      {
        id: B,
        text: `[outcome] fulfilled: x, for [[yard#^${A}]] #stated (by:ada 2026-07-02) src:[[Log]]`,
      },
    ]);
    screen.getByText('It is dated before the period that the prediction names was over.');
    screen.getByText('The dates do not show that the prediction was made before this outcome.');
    screen.getByText(/so its stamp does not show that it was made before\.$/);
  });

  it('says that the server shortened a line', () => {
    showLines([before, after({ record: { cut: true } })]);
    screen.getByText(/a qualification may be missing/);
  });

  it('says that a replacement was not read, without its words', () => {
    showLines([{ ...before, record: { superseded_by: [noteLoc('other.md', B, 3)] } }]);
    screen.getByText('A line that replaces it was not read.');
    expect(screen.queryByText(/other\.md/)).toBeNull();
  });

  it('lists an outcome that names no prediction, and says when there is nothing', () => {
    const lost = {
      id: B,
      text: text(`[outcome] fulfilled: x, for [[yard#^${C}]]`, '2026-07-02'),
    };
    const { unmount } = showLines([lost]);
    screen.getByText('These outcome lines name no prediction among the lines read:');
    unmount();
    showLines([{ id: A, text: text('[fact] It is red', '2026-01-02') }]);
    screen.getByText('The lines read hold no replaced position and no prediction.');
  });

  it('says that a correction of the outcome was not read', () => {
    const by = [noteLoc('yard.md', C, 5), noteLoc('other.md', 'dddddddddddd', 3)];
    showLines([
      { id: A, text: text('[prediction] Rain', '2026-03-01') },
      {
        id: B,
        text: text(`[outcome] fulfilled: x, for [[yard#^${A}]]`, '2026-07-02'),
        record: { superseded_by: by },
      },
      {
        id: C,
        text: text(`[supersedes] not fulfilled: y, replaces [[yard#^${B}]]`, '2026-07-05'),
      },
    ]);
    card(/recorded as not fulfilled/).getByText(/^A line that replaces a recorded outcome was not/);
  });

  it('titles a prediction whose outcomes disagree and are disputed, and one judged too soon', () => {
    const told = (id: string, body: string) => ({
      id,
      text: text(`${body} [[yard#^${A}]]`, '2026-07-02'),
    });
    showLines([
      { id: A, text: text('[prediction] @effective:2026-09-01 Rain', '2026-03-01') },
      told(B, '[outcome] fulfilled: x, for'),
      told(C, '[outcome] not fulfilled: x, for'),
      told('dddddddddddd', '[contradiction] No'),
    ]);
    const both = card(/^Prediction: the recorded outcomes disagree \(disputed\): Rain$/);
    expect(
      both.getAllByText('It is dated before the period that the prediction names had started.'),
    ).toHaveLength(2);
  });

  it('tells an objection to an outcome since replaced from one to the outcome shown', () => {
    const lines = (target: string) => [
      { id: A, text: text('[prediction] Rain', '2026-03-01') },
      { id: B, text: text(`[outcome] fulfilled: x, for [[yard#^${A}]]`, '2026-07-02') },
      {
        id: C,
        text: text(`[supersedes] not fulfilled: y, replaces [[yard#^${B}]]`, '2026-07-05'),
      },
      { id: 'dddddddddddd', text: text(`[contradiction] No [[yard#^${target}]]`, '2026-07-06') },
    ];
    const { unmount } = showLines(lines(B));
    // The objection is kept and left open, and the verdict shown is not the disputed one.
    const earlier = card(/^Prediction: recorded as not fulfilled: Rain$/);
    earlier.getByText('Still disputed');
    earlier.getByText(
      'This line contradicts an earlier outcome that was replaced. Nothing on record says whether the replacement settles it.',
    );
    expect(earlier.queryByText('This line contradicts the outcome.')).toBeNull();
    unmount();
    const current = showLines(lines(C));
    card(/^Prediction: recorded as not fulfilled \(disputed\): Rain$/).getByText(
      'This line contradicts the outcome.',
    );
    current.unmount();
    // One objection to both: neither sentence takes back what the other says.
    showLines(lines(`${B}]] [[yard#^${C}`));
    const both = card(/^Prediction: recorded as not fulfilled \(disputed\): Rain$/);
    expect(both.getAllByText(/^This line contradicts/).map((p) => p.textContent)).toEqual([
      'This line contradicts an earlier outcome that was replaced. Nothing on record says whether the replacement settles it.',
      'This line contradicts the outcome.',
    ]);
  });

  it('says that an outcome does not hold yet', () => {
    showLines([
      { id: A, text: text('[prediction] Rain', '2026-03-01') },
      {
        id: B,
        text: text(
          `[outcome] @effective:2027-01-01 fulfilled: x, for [[yard#^${A}]]`,
          '2026-07-02',
        ),
      },
    ]);
    screen.getByText('This line: Not current yet. It starts on 2027-01-01.');
  });

  it('says that the period of a prediction is over', () => {
    showLines([
      { id: A, text: text('[prediction] @effective[2026-06-01,2026-07-01) Rain', '2026-03-01') },
    ]);
    screen.getByText('No outcome is among the lines read, though its period ended on 2026-07-01.');
  });

  it('shows only the notes it was given', () => {
    const { container } = show(ORCHARD_READS.slice(1));
    expect(container.textContent).not.toMatch(/bees|by hand|frost/);
  });
});
