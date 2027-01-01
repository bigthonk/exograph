import '../../test/classic-atlas';
// #696, in the whole app: the scrubber's timelapse over the late correction of
// eval/time_axes, over vaults that close, a large one, and an empty year. The question is
// `known-feb-20`: what did the notes give for 20 February, and when did they learn otherwise?

import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '../../api/client';
import type { ReadResult } from '../../api/generated';
import { quietCanvas, recordingContext, renderApp, withPath2D } from '../../atlas/test-helpers';
import { publishMemoryChange } from '../../live/changes';
import { SyntheticServer, type SyntheticVaults } from '../history/synthetic';
import { HARBOR, HARBOR_VAULTS, REFUNDS, SHIPPING } from '../history/testing';
import { made, text } from '../reflections/testing';
import { STEP_MS } from './stage';
import { clientOf, fleet } from './testing';
// Loaded here, so that no test waits for it.
import './Timelapse';

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'], now: new Date('2026-06-01T12:00:00') });
  quietCanvas();
});
afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

const YARD = 'team/yard';
const TWO: SyntheticVaults = {
  ...HARBOR_VAULTS,
  [YARD]: [
    {
      path: 'plans/gate.md',
      title: 'Gate',
      lines: [{ id: 'g', written: '2026-05-01', date: '2026-05-01' }],
    },
  ],
};
const PLACE = `/atlas?vault=${encodeURIComponent(HARBOR)}&note=${encodeURIComponent(REFUNDS)}`;

function setup(vaults: SyntheticVaults = HARBOR_VAULTS, path = PLACE, read = Object.keys(vaults)) {
  const server = new SyntheticServer(vaults);
  server.today = '2026-06-01';
  const client = clientOf(server, vaults, read);
  const router = renderApp(client, path);
  return { user: userEvent.setup(), server, client, router };
}

const toggle = () => screen.findByRole('button', { name: 'Timelapse' });
const sheet = () => screen.findByRole('region', { name: 'Timelapse' });
const day = () => screen.findByTestId('timelapse-day');
const closed = () =>
  waitFor(() => {
    expect(screen.queryByRole('region', { name: 'Timelapse' })).toBeNull();
  });

async function open(user: ReturnType<typeof userEvent.setup>) {
  await user.click(await toggle());
  await day();
  return within(await sheet());
}

async function show(user: ReturnType<typeof userEvent.setup>, from: string, to: string) {
  fireEvent.change(screen.getByLabelText('From'), { target: { value: from } });
  fireEvent.change(screen.getByLabelText('To'), { target: { value: to } });
  await user.click(screen.getByRole('button', { name: 'Show' }));
}

/** The rows of the list of every day. */
function rows() {
  const list = screen.getByRole('region', { name: 'Every day in words' });
  return within(list)
    .getAllByRole('listitem')
    .map((row) => row.textContent);
}

describe('the late correction', () => {
  it('is on its day of effect in one reading, and on its stamp in the other', async () => {
    const { user } = setup();
    await open(user);
    await show(user, '2026-02-01', '2026-06-01');
    await day();
    expect(rows().find((row) => row.includes('2026-02-16'))).toMatch(
      /1 note changed.*Harbor refunds/,
    );
    expect(rows().some((row) => row.includes('2026-03-10'))).toBe(false);

    await user.selectOptions(screen.getByLabelText('Read time by'), 'When written down');
    await user.click(screen.getByRole('button', { name: 'Show' }));
    await waitFor(() => {
      expect(screen.getByText(/lines stamped by then/)).toBeVisible();
    });
    expect(screen.getByText(/It does not prove when the vault first held it/)).toBeVisible();
    expect(rows().some((row) => row.includes('2026-02-16'))).toBe(false);
    expect(rows().find((row) => row.includes('2026-03-10'))).toMatch(
      /1 note changed.*Harbor refunds/,
    );
    // A day by stamps is no day of the map, which goes by effect.
    expect(screen.queryByRole('button', { name: 'Open the map on this day' })).toBeNull();
  });

  it('opens the evidence of the reversal in place, and Escape goes back a step at a time', async () => {
    const { user, client } = setup();
    await open(user);
    await show(user, '2026-02-01', '2026-06-01');
    const calls = client.calls.length;
    await user.click(await screen.findByRole('button', { name: 'Show 2026-02-16' }));
    expect(await day()).toHaveTextContent('2026-02-16');
    expect(screen.getByText('replacement')).toBeVisible();
    expect(client.calls).toHaveLength(calls);

    await user.click(screen.getByRole('button', { name: 'Evidence: Harbor refunds' }));
    const evidence = within(
      await screen.findByRole('region', { name: 'Evidence: Harbor refunds' }),
    );
    expect(evidence.getByRole('heading', { name: 'Evidence: Harbor refunds' })).toHaveFocus();
    expect(evidence.getByText(/not as they stood on 2026-02-16/)).toBeVisible();
    expect(await evidence.findByRole('heading', { name: 'Changes of position' })).toBeVisible();
    // The days are out of the way, not gone.
    expect(screen.getByTestId('timelapse-day')).not.toBeVisible();

    await user.keyboard('{Escape}');
    expect(screen.getByRole('button', { name: 'Evidence: Harbor refunds' })).toHaveFocus();
    expect(await day()).toHaveTextContent('2026-02-16');
    await user.keyboard('{Escape}');
    await closed();
    expect(await toggle()).toHaveFocus();
  });

  it('marks evidence recorded after the selected day, clears it past recording, and returns focus with the keyboard', async () => {
    const { user } = setup();
    await open(user);
    await show(user, '2026-02-01', '2026-06-01');
    await day();

    // Pause on 2026-02-16 (when the backdated 80-euro correction applies, before its 2026-03-10 stamp).
    const feb16 = await screen.findByRole('button', { name: 'Show 2026-02-16' });
    feb16.focus();
    await user.keyboard('{Enter}');
    expect(await day()).toHaveTextContent('2026-02-16');

    const openEvidence = screen.getByRole('button', { name: 'Evidence: Harbor refunds' });
    openEvidence.focus();
    await user.keyboard('{Enter}');
    const evidence = within(
      await screen.findByRole('region', { name: 'Evidence: Harbor refunds' }),
    );
    expect(evidence.getByRole('heading', { name: 'Evidence: Harbor refunds' })).toHaveFocus();
    const selectedDay = evidence.getByTestId('evidence-selected-day');
    expect(selectedDay).toHaveTextContent('Selected day: 2026-02-16');
    expect(selectedDay.parentElement).toHaveClass('sticky', 'top-0');
    const afterGroup = within(
      await evidence.findByRole('group', { name: 'Recorded after 2026-02-16 (by stamp)' }),
    );
    expect(afterGroup.getByText('line limit-80')).toBeVisible();
    expect(
      afterGroup.getByText(
        /Stamped 2026-03-10 \(22 days after 2026-02-16\)\. Applies on 2026-02-16 by effective dates \(backdated\)\./,
      ),
    ).toBeVisible();
    const byGroup = within(
      evidence.getByRole('group', { name: 'Already recorded by 2026-02-16 (by stamp)' }),
    );
    expect(byGroup.getByText('line limit-50')).toBeVisible();
    expect(byGroup.getByText(/Stamped 2026-02-02 \(on or before 2026-02-16\)\./)).toBeVisible();
    expect(evidence.getByRole('heading', { name: 'Changes of position' })).toBeVisible();

    // Keyboard users can tab straight to "Jump to reflection cards" and skip the availability list.
    await user.tab();
    expect(evidence.getByRole('button', { name: 'Back to the timelapse' })).toHaveFocus();
    await user.tab();
    const jump = evidence.getByRole('button', { name: 'Jump to reflection cards' });
    expect(jump).toHaveFocus();
    await user.keyboard('{Enter}');
    expect(
      evidence.getByRole('heading', { name: 'Changes of position' }).closest('[tabindex="-1"]'),
    ).toHaveFocus();

    // Return with Escape: focus goes back to the Evidence button.
    await user.keyboard('{Escape}');
    expect(screen.getByRole('button', { name: 'Evidence: Harbor refunds' })).toHaveFocus();

    // Move to a strictly post-recording day (2026-03-11) and re-inspect with the keyboard.
    await show(user, '2026-03-11', '2026-03-11');
    expect(await day()).toHaveTextContent('2026-03-11');

    const openPast = screen.getByRole('button', { name: 'Evidence: Harbor refunds' });
    openPast.focus();
    await user.keyboard('{Enter}');
    const pastEvidence = within(
      await screen.findByRole('region', { name: 'Evidence: Harbor refunds' }),
    );
    expect(pastEvidence.getByTestId('evidence-selected-day')).toHaveTextContent(
      'Selected day: 2026-03-11',
    );
    expect(
      await pastEvidence.findByText(
        'All 2 read items carry stamps on or before 2026-03-11; none is stamped after 2026-03-11.',
      ),
    ).toBeVisible();
    expect(pastEvidence.queryByRole('group', { name: /^Recorded after/ })).toBeNull();
    const pastBy = within(
      pastEvidence.getByRole('group', { name: 'Already recorded by 2026-03-11 (by stamp)' }),
    );
    expect(pastBy.getByText('line limit-50')).toBeVisible();
    expect(pastBy.getByText('line limit-80')).toBeVisible();

    // Return via keyboard on "Back to the timelapse": focus returns to the Evidence button.
    await user.tab();
    const back = pastEvidence.getByRole('button', { name: 'Back to the timelapse' });
    expect(back).toHaveFocus();
    await user.keyboard('{Enter}');
    expect(screen.getByRole('button', { name: 'Evidence: Harbor refunds' })).toHaveFocus();
  });

  it('paginates long availability lists, keeps shortened prediction periods unknown, and labels note fallback links', async () => {
    const many = Array.from({ length: 15 }, (_, i) => ({
      id: `obs${String(i).padStart(2, '0')}`,
      category: i === 0 ? 'prediction' : 'fact',
      written: '2026-02-01',
      date: '2026-02-01',
    }));
    const vaults: SyntheticVaults = {
      [HARBOR]: [{ path: REFUNDS, title: 'Harbor refunds', lines: many }],
    };
    const { user, server } = setup(vaults);
    const read = server.call.bind(server);
    server.call = (async (tool: 'read', args: never, options: never) => {
      const answer = await read(tool, args, options);
      if ((tool as string) !== 'read') return answer;
      const lines = (
        answer as { lines?: Array<{ loc: { line_id?: string; cut?: true }; cut?: true }> }
      ).lines;
      if (lines?.[0]) {
        lines[0].cut = true;
        lines[0].loc.cut = true;
      }
      return answer;
    }) as typeof server.call;
    await open(user);
    await show(user, '2026-02-16', '2026-02-16');
    await day();

    await user.click(screen.getByRole('button', { name: 'Evidence: Harbor refunds' }));
    const evidence = within(
      await screen.findByRole('region', { name: 'Evidence: Harbor refunds' }),
    );
    const byGroup = within(
      await evidence.findByRole('group', { name: 'Already recorded by 2026-02-16 (by stamp)' }),
    );
    expect(byGroup.getAllByRole('listitem')).toHaveLength(12);
    // Shortened prediction must not claim "Period named: none".
    expect(byGroup.getByText(/Period named: unknown \(line shortened by server\)/)).toBeVisible();
    // Cut line location falls back to the note destination and labels it as opening the note.
    const noteLink = byGroup.getByRole('link', { name: /Open note in the Inspector/ });
    expect(noteLink).toHaveAttribute(
      'href',
      `/inspect?vault=${encodeURIComponent(HARBOR)}&note=${encodeURIComponent(REFUNDS)}`,
    );
    // Walk sequentially by keyboard from the focused heading through every shown link to "Show 3 more items".
    expect(evidence.getByRole('heading', { name: 'Evidence: Harbor refunds' })).toHaveFocus();
    await user.tab();
    expect(evidence.getByRole('button', { name: 'Back to the timelapse' })).toHaveFocus();
    await user.tab();
    expect(evidence.getByRole('button', { name: 'Jump to reflection cards' })).toHaveFocus();
    const links = byGroup.getAllByRole('link');
    expect(links).toHaveLength(12);
    for (const link of links) {
      await user.tab();
      expect(link).toHaveFocus();
    }
    await user.tab();
    const more = byGroup.getByRole('button', { name: 'Show 3 more items' });
    expect(more).toHaveFocus();
    await user.keyboard('{Enter}');
    const items = byGroup.getAllByRole('listitem');
    expect(items).toHaveLength(15);
    expect(items[12]).toHaveFocus();
  });

  it('does not contradict a prediction without a line id in the empty-card message', async () => {
    const vaults: SyntheticVaults = {
      [HARBOR]: [
        {
          path: REFUNDS,
          title: 'Harbor refunds',
          lines: [
            {
              id: 'pred-no-id',
              category: 'prediction',
              written: '2026-03-10',
              date: '2026-02-10',
            },
          ],
        },
      ],
    };
    const { user, server } = setup(vaults);
    const read = server.call.bind(server);
    server.call = (async (tool: 'read', args: never, options: never) => {
      const answer = await read(tool, args, options);
      if ((tool as string) !== 'read') return answer;
      const lines = (answer as { lines?: Array<{ loc: { line_id?: string } }> }).lines;
      if (lines?.[0]) delete lines[0].loc.line_id;
      return answer;
    }) as typeof server.call;
    await open(user);
    await show(user, '2026-02-16', '2026-02-16');
    await day();

    await user.click(screen.getByRole('button', { name: 'Evidence: Harbor refunds' }));
    const evidence = within(
      await screen.findByRole('region', { name: 'Evidence: Harbor refunds' }),
    );
    const afterGroup = within(
      await evidence.findByRole('group', { name: 'Recorded after 2026-02-16 (by stamp)' }),
    );
    expect(afterGroup.getByText('line pred-no-id')).toBeVisible();
    expect(afterGroup.getByRole('link', { name: /Open note in the Inspector/ })).toBeVisible();
    expect(
      evidence.getByText(/No reflection card could be built from what was read of this note/),
    ).toBeVisible();
    expect(evidence.queryByText(/No replaced position and no prediction was found/)).toBeNull();
  });

  it('labels unknown and coarse recording times explicitly without inferring from effective dates', async () => {
    const vaults: SyntheticVaults = {
      [HARBOR]: [
        {
          path: REFUNDS,
          title: 'Harbor refunds',
          lines: [
            {
              id: 'unstamped',
              category: 'decision',
              date: '2026-01-10',
              effective: { from: '2026-01-10' },
            },
            {
              id: 'month-stamp',
              category: 'fact',
              written: '2026-02',
              date: '2026-02-05',
            },
            {
              id: 'day-stamp',
              category: 'fact',
              written: '2026-02-01',
              date: '2026-02-01',
            },
          ],
        },
      ],
    };
    const { user } = setup(vaults);
    await open(user);
    await show(user, '2026-02-16', '2026-03-01');
    await day();

    await user.click(screen.getByRole('button', { name: 'Evidence: Harbor refunds' }));
    const feb = within(await screen.findByRole('region', { name: 'Evidence: Harbor refunds' }));
    expect(feb.getByTestId('evidence-selected-day')).toHaveTextContent('Selected day: 2026-02-16');
    const unknownFeb = within(await feb.findByRole('group', { name: 'Recording time unknown' }));
    expect(unknownFeb.getByText('line unstamped')).toBeVisible();
    expect(
      unknownFeb.getByText(/Effective and observation dates do not establish recording time/),
    ).toBeVisible();
    expect(unknownFeb.getByText('line month-stamp')).toBeVisible();
    expect(unknownFeb.getByText(/Stamp 2026-02 spans 2026-02-16/)).toBeVisible();
    const byFeb = within(
      feb.getByRole('group', { name: 'Already recorded by 2026-02-16 (by stamp)' }),
    );
    expect(byFeb.getByText('line day-stamp')).toBeVisible();
    expect(feb.queryByRole('group', { name: /^Recorded after/ })).toBeNull();
    expect(
      feb.getByText(
        /recording time is unknown for 2 items, so whether they became available after 2026-02-16 is not known/,
      ),
    ).toBeVisible();

    await user.keyboard('{Escape}');
    await show(user, '2026-03-01', '2026-03-01');
    await day();
    await user.click(screen.getByRole('button', { name: 'Evidence: Harbor refunds' }));
    const mar = within(await screen.findByRole('region', { name: 'Evidence: Harbor refunds' }));
    expect(mar.getByTestId('evidence-selected-day')).toHaveTextContent('Selected day: 2026-03-01');
    const byMar = within(
      await mar.findByRole('group', { name: 'Already recorded by 2026-03-01 (by stamp)' }),
    );
    expect(byMar.getByText('line day-stamp')).toBeVisible();
    expect(byMar.getByText('line month-stamp')).toBeVisible();
    const unknownMar = within(mar.getByRole('group', { name: 'Recording time unknown' }));
    expect(unknownMar.getByText('line unstamped')).toBeVisible();
    expect(unknownMar.queryByText('line month-stamp')).toBeNull();
  });

  it('distinguishes missing linked evidence from a negative result', async () => {
    const { user, server } = setup();
    await open(user);
    await show(user, '2026-02-01', '2026-06-01');
    await user.selectOptions(screen.getByLabelText('Read time by'), 'When written down');
    await user.click(screen.getByRole('button', { name: 'Show' }));
    await user.click(await screen.findByRole('button', { name: 'Show 2026-03-10' }));
    // Linked note fails while the vault itself remains open.
    server.onCall = (call) => {
      if (call.route === 'read' && call.args.note === SHIPPING) {
        throw new ApiError(404, 'not_found', 'none');
      }
    };
    await user.click(screen.getByRole('button', { name: 'Evidence: Harbor refunds' }));
    const evidence = within(
      await screen.findByRole('region', { name: 'Evidence: Harbor refunds' }),
    );
    expect(
      await evidence.findByText(
        /None of the 2 read items is stamped after 2026-03-10, but some evidence was not read whole/,
      ),
    ).toBeVisible();
    expect(evidence.getByText(/1 linked note could not be read/)).toBeVisible();
  });

  /**
   * The app over two notes of the yard, whose `read` answers are `reads`: lines with words
   * and pointers, which the synthetic server does not write.
   */
  function yard(reads: ReadResult[], notes: SyntheticVaults[string], note: string) {
    const place = `/atlas?vault=${encodeURIComponent(YARD)}&note=${encodeURIComponent(note)}`;
    const app = setup({ [YARD]: notes }, place);
    const answer = app.server.call.bind(app.server);
    app.server.call = (async (tool: 'read', args: { note?: string }, options: never) => {
      const given = await answer(tool, args as never, options);
      if ((tool as string) !== 'read') return given;
      return reads.find((r) => 'note' in r.loc && r.loc.note === args.note) ?? given;
    }) as typeof app.server.call;
    return app;
  }
  const [A, B, C, D] = ['a', 'b', 'c', 'd'].map((c) => c.repeat(12)) as [
    string,
    string,
    string,
    string,
  ];

  it('lists the outcome of a replacement in a linked note, and keeps the cards of the note', async () => {
    const reads = made({
      'forecast.md': [{ id: A, text: `[prediction] ${text('Forty crates arrive', '2026-02-01')}` }],
      'revised.md': [
        {
          id: B,
          text: `[supersedes] ${text(`[[forecast#^${A}]] Fifty crates arrive`, '2026-02-10')}`,
        },
        {
          id: C,
          text: `[outcome] ${text(`fulfilled: fifty crates came, for [[revised#^${B}]]`, '2026-03-10')}`,
        },
        { id: D, text: `[fact] ${text('It rained on the quay', '2026-03-13')}` },
      ],
    });
    const { user } = yard(
      reads,
      [
        {
          path: 'forecast.md',
          title: 'Forecast',
          lines: [
            { id: 'a', category: 'prediction', written: '2026-02-01', date: '2026-02-01' },
            // The map shows a note on a day when a line of it applies: the first is replaced.
            { id: 'still', written: '2026-02-01', date: '2026-02-01' },
          ],
        },
        {
          path: 'revised.md',
          title: 'Revised',
          lines: [
            {
              id: 'b',
              written: '2026-02-10',
              date: '2026-02-10',
              supersedes: 'forecast.md#a',
            },
          ],
        },
      ],
      'forecast.md',
    );
    await open(user);
    await show(user, '2026-02-20', '2026-02-20');
    await day();

    await user.click(screen.getByRole('button', { name: 'Evidence: Forecast' }));
    const evidence = within(await screen.findByRole('region', { name: 'Evidence: Forecast' }));
    // The replacement is of 10 February and its outcome of 10 March: read in the same note.
    const afterGroup = within(
      await evidence.findByRole('group', { name: 'Recorded after 2026-02-20 (by stamp)' }),
    );
    const late = afterGroup.getAllByRole('listitem');
    expect(late).toHaveLength(1);
    expect(late[0]).toHaveTextContent(/^Outcome/);
    expect(late[0]).toHaveTextContent('fulfilled: fifty crates came');
    expect(late[0]).toHaveTextContent('Stamped 2026-03-10 (18 days after 2026-02-20).');
    expect(
      evidence.getByText(
        '1 item stamped after 2026-02-20; 2 items stamped on or before 2026-02-20.',
      ),
    ).toBeVisible();
    expect(evidence.queryByText(/none is stamped after/)).toBeNull();
    const byGroup = within(
      evidence.getByRole('group', { name: 'Already recorded by 2026-02-20 (by stamp)' }),
    );
    expect(byGroup.getAllByRole('listitem')).toHaveLength(2);
    // A line of the linked note that is about neither is no evidence of this one.
    expect(evidence.queryByText(/It rained on the quay/)).toBeNull();
    // The cards are those of the note, as before: the outcome's card belongs to the other.
    expect(evidence.getByRole('heading', { name: 'Changes of position' })).toBeVisible();
    expect(evidence.getByRole('heading', { name: 'Outcome not known' })).toBeVisible();
    expect(evidence.queryByRole('heading', { name: 'Predictions and outcomes' })).toBeNull();
  });

  it('lists the outcome of a replacement that only a shortened list names, and says what is missing', async () => {
    const X = 'e'.repeat(12);
    const reads = made({
      'forecast.md': [{ id: A, text: `[prediction] ${text('Forty crates arrive', '2026-02-01')}` }],
      'other.md': [
        {
          id: X,
          text: `[supersedes] ${text(`[[forecast#^${A}]] Forty-five crates arrive`, '2026-02-05')}`,
        },
      ],
      'revised.md': [
        {
          id: B,
          text: `[supersedes] ${text(`[[forecast#^${A}]] Fifty crates arrive`, '2026-02-10')}`,
        },
        {
          id: C,
          text: `[outcome] ${text(`fulfilled: fifty crates came, for [[revised#^${B}]]`, '2026-03-10')}`,
        },
        { id: D, text: `[fact] ${text('It rained on the quay', '2026-03-13')}` },
      ],
    });
    const [forecast, ...rest] = reads;
    const first = forecast?.lines?.[0];
    const [locX, locB] = first?.superseded_by ?? [];
    if (!forecast || !first || !locX || !locB) throw new Error('expected two replacements');
    expect([locX.line_id, locB.line_id]).toEqual([X, B]);
    // The server cut the prediction: one replacement is left on the line, and the note's own
    // list, shortened too, names both.
    const cut: ReadResult = {
      ...forecast,
      lines: [{ ...first, cut: true, superseded_by: [locX] }],
      superseded: [{ line: first.loc.lines?.[0] ?? 0, by: [locX, locB], cut: true }],
    };
    const { user } = yard(
      [cut, ...rest],
      [
        {
          path: 'forecast.md',
          title: 'Forecast',
          lines: [
            { id: 'a', category: 'prediction', written: '2026-02-01', date: '2026-02-01' },
            // The map shows a note on a day when a line of it applies: the first is replaced.
            { id: 'still', written: '2026-02-01', date: '2026-02-01' },
          ],
        },
        {
          path: 'other.md',
          title: 'Other',
          lines: [
            { id: 'x', written: '2026-02-05', date: '2026-02-05', supersedes: 'forecast.md#a' },
          ],
        },
        {
          path: 'revised.md',
          title: 'Revised',
          lines: [
            { id: 'b', written: '2026-02-10', date: '2026-02-10', supersedes: 'forecast.md#a' },
          ],
        },
      ],
      'forecast.md',
    );
    await open(user);
    await show(user, '2026-02-20', '2026-02-20');
    await day();

    await user.click(screen.getByRole('button', { name: 'Evidence: Forecast' }));
    const region = await screen.findByRole('region', { name: 'Evidence: Forecast' });
    const evidence = within(region);
    const times = (box: HTMLElement, words: string) => box.textContent.split(words).length - 1;
    /** How often `words` stand in the evidence outside the list of availability: on a card. */
    const onCards = (words: string) =>
      times(region, words) -
      times(evidence.getByRole('region', { name: 'Evidence availability for 2026-02-20' }), words);
    // The outcome of 10 March was read whole, in the note of the replacement: listed once.
    const afterGroup = within(
      await evidence.findByRole('group', { name: 'Recorded after 2026-02-20 (by stamp)' }),
    );
    const late = afterGroup.getAllByRole('listitem');
    expect(late).toHaveLength(1);
    expect(late[0]).toHaveTextContent(/^Outcome/);
    expect(late[0]).toHaveTextContent('fulfilled: fifty crates came');
    expect(late[0]).toHaveTextContent('Stamped 2026-03-10 (18 days after 2026-02-20).');
    // The shortened list may have held more: the warning stays beside the count.
    expect(
      evidence.getByText(
        '1 item stamped after 2026-02-20; 3 items stamped on or before 2026-02-20. Some evidence was not read whole, so more items from after 2026-02-20 or with unknown recording time may be missing.',
      ),
    ).toBeVisible();
    expect(evidence.queryByText(/is stamped after 2026-02-20, but/)).toBeNull();
    const byGroup = within(
      evidence.getByRole('group', { name: 'Already recorded by 2026-02-20 (by stamp)' }),
    );
    expect(byGroup.getAllByRole('listitem')).toHaveLength(3);
    // A line of the linked note that is about neither is no evidence of this one.
    expect(evidence.queryByText(/It rained on the quay/)).toBeNull();
    // The cards are those of the note by the lists as the server gave them: the replacement
    // that only the shortened list names is on none, and neither is its outcome.
    expect(evidence.getByRole('heading', { name: 'Changes of position' })).toBeVisible();
    expect(evidence.getByRole('heading', { name: 'Outcome not known' })).toBeVisible();
    expect(evidence.queryByRole('heading', { name: 'Predictions and outcomes' })).toBeNull();
    expect(byGroup.getAllByRole('listitem')[2]).toHaveTextContent('Fifty crates arrive');
    expect(onCards('Fifty crates arrive')).toBe(0);
    expect(onCards('fulfilled: fifty crates came')).toBe(0);
    // The replacement that the line still names is on a card as before.
    expect(onCards('Forty-five crates arrive')).toBeGreaterThan(0);
  });

  it('claims no backdating for a replacement whose earlier line could not be read', async () => {
    const period = '@effective[2026-03-01,2026-05-01)';
    const reads = made({
      'forecast.md': [
        { id: A, text: `[prediction] ${period} ${text('Forty crates arrive', '2026-02-01')}` },
      ],
      'revised.md': [
        {
          id: B,
          text: `[supersedes] ${period} ${text(`[[forecast#^${A}]] Fifty crates arrive`, '2026-03-10', '#stated', '2026-04-01')}`,
        },
      ],
    });
    const { user, server } = yard(
      reads,
      [
        {
          path: 'forecast.md',
          title: 'Forecast',
          lines: [{ id: 'a', category: 'prediction', written: '2026-02-01', date: '2026-02-01' }],
        },
        {
          path: 'revised.md',
          title: 'Revised',
          lines: [
            {
              id: 'b',
              written: '2026-04-01',
              date: '2026-03-10',
              effective: { from: '2026-03-01', to: '2026-05-01' },
              supersedes: 'forecast.md#a',
            },
          ],
          relations: [{ name: 'relates_to', note: 'forecast.md' }],
        },
      ],
      'revised.md',
    );
    await open(user);
    await show(user, '2026-03-15', '2026-03-15');
    await day();

    const stamped = 'Stamped 2026-04-01 (17 days after 2026-03-15).';
    const openRevised = async () => {
      await user.click(screen.getByRole('button', { name: 'Evidence: Revised' }));
      const evidence = within(await screen.findByRole('region', { name: 'Evidence: Revised' }));
      const afterGroup = within(
        await evidence.findByRole('group', { name: 'Recorded after 2026-03-15 (by stamp)' }),
      );
      expect(afterGroup.getAllByRole('listitem')).toHaveLength(1);
      return { evidence, afterGroup };
    };

    // The prediction is read: its replacement names a forecast period, and no backdating.
    const whole = await openRevised();
    expect(whole.afterGroup.getByText(stamped)).toBeVisible();
    expect(whole.afterGroup.getByText(/^Period named: /)).toBeVisible();
    expect(whole.evidence.queryByText(/backdated/)).toBeNull();
    await user.keyboard('{Escape}');

    // The note of the prediction fails, in a vault that stays open.
    server.onCall = (call) => {
      if (call.route === 'read' && call.args.note === 'forecast.md') {
        throw new ApiError(500, 'internal', 'no');
      }
    };
    const part = await openRevised();
    expect(
      part.afterGroup.getByText(
        `${stamped} Not marked as backdated: what it replaces was not read whole, so its effective dates may be a forecast period.`,
      ),
    ).toBeVisible();
    expect(part.evidence.queryByText(/\(backdated\)/)).toBeNull();
    expect(part.evidence.getByText(/1 linked note could not be read/)).toBeVisible();
    expect(part.evidence.getByText(/Some evidence was not read whole/)).toBeVisible();
  });
});

describe('the original viewpoint', () => {
  it('is as it was after a close: address, history, selection and day', async () => {
    const { user, router } = setup(HARBOR_VAULTS, `${PLACE}&as_of=2026-02-20`);
    await waitFor(() => {
      expect(screen.getByTestId('atlas-as-of')).toHaveTextContent('2026-02-20');
    });
    const before = { ...router.state.location };
    const moves: string[] = [];
    const stop = router.subscribe(({ location }) => moves.push(location.key));
    const inSheet = await open(user);
    // It starts from the day in view, and the page under it rests: a zoom would move the map.
    for (const name of ['Zoom in', 'Compare', 'Now']) {
      const button = screen.getByRole('button', { name, hidden: true });
      expect(button.closest('[inert]'), name).not.toBeNull();
    }
    expect(screen.getByLabelText('From')).toHaveValue('2026-02-20');
    expect(
      screen.getByRole('slider', { name: 'View the brain as of', hidden: true }).closest('[inert]'),
    ).not.toBeNull();
    await user.click(inSheet.getByRole('button', { name: 'Next day' }));
    await user.click(inSheet.getByRole('button', { name: 'Close the timelapse' }));
    await closed();
    stop();
    expect(moves).toEqual([]);
    expect(router.state.location).toEqual(before);
    expect(screen.getByTestId('atlas-as-of')).toHaveTextContent('2026-02-20');
    expect(document.querySelector('main [inert]')).toBeNull();
    // Now still returns.
    await user.click(screen.getByRole('button', { name: 'Now' }));
    await waitFor(() => {
      expect(screen.getByTestId('atlas-as-of')).toHaveTextContent('Now');
    });
  });

  it('brings an open comparison back', async () => {
    const { user, router, client } = setup(HARBOR_VAULTS, `${PLACE}&compare=open`);
    const comparison = await screen.findByRole('region', { name: /^Before and after/ });
    await within(comparison).findAllByRole('article');
    comparison.scrollTop = 120;
    const reads = client.calls.filter(({ tool }) => tool === 'read').length;
    const { search } = router.state.location;
    await open(user);
    // The same sheet under this one, at the place it was read to.
    expect(comparison).toBeInTheDocument();
    expect(comparison).toHaveAttribute('inert');
    await user.keyboard('{Escape}');
    await closed();
    expect(comparison).toBeInTheDocument();
    expect(comparison).not.toHaveAttribute('inert');
    expect(comparison.scrollTop).toBe(120);
    expect(client.calls.filter(({ tool }) => tool === 'read')).toHaveLength(reads);
    // The map stays covered by it, as before.
    expect(comparison.parentElement?.previousElementSibling).toHaveAttribute('inert');
    expect(router.state.location.search).toBe(search);
  });

  it('keeps the map at rest when the comparison under it goes', async () => {
    const { user, router } = setup(HARBOR_VAULTS, `${PLACE}&compare=open`);
    const comparison = await screen.findByRole('region', { name: /^Before and after/ });
    const map = comparison.parentElement?.previousElementSibling;
    await open(user);
    await router.navigate(PLACE, { replace: true });
    await waitFor(() => {
      expect(comparison).not.toBeInTheDocument();
    });
    expect(await sheet()).toBeVisible();
    expect(map).toHaveAttribute('inert');
    await user.keyboard('{Escape}');
    await closed();
    expect(map).not.toHaveAttribute('inert');
  });

  it('drops a step of the scrubber that had not settled', async () => {
    const { user, router } = setup();
    const slider = await screen.findByRole('slider', { name: 'View the brain as of' });
    await waitFor(() => {
      expect(slider).toBeEnabled();
    });
    fireEvent.change(slider, { target: { value: '0' } });
    fireEvent.click(await toggle());
    await day();
    await new Promise((resolve) => setTimeout(resolve, 400));
    expect(router.state.location.search).not.toMatch(/as_of/);
    await user.keyboard('{Escape}');
    await closed();
    expect(screen.getByTestId('atlas-as-of')).toHaveTextContent('Now');
  });

  it('is left only when asked: a day opens on the map, and Back returns', async () => {
    const { user, router } = setup();
    await open(user);
    await user.click(screen.getByRole('button', { name: 'Show 2026-02-16' }));
    await user.click(screen.getByRole('button', { name: 'Open the map on this day' }));
    await closed();
    await waitFor(() => {
      expect(screen.getByTestId('atlas-as-of')).toHaveTextContent('2026-02-16');
    });
    expect(router.state.location.search).toMatch(/as_of=2026-02-16/);
    await router.navigate(-1);
    await waitFor(() => {
      expect(screen.getByTestId('atlas-as-of')).toHaveTextContent('Now');
    });
    expect(router.state.location.search).not.toMatch(/as_of/);
  });

  it('starts from a date that was just typed, whose map is still on its way', async () => {
    const { user, server, router } = setup();
    await waitFor(() => {
      expect(document.body).toHaveTextContent(/2 notes/);
    });
    let release: () => void = () => undefined;
    const held = new Promise<void>((resolve) => {
      release = resolve;
    });
    server.onCall = () => held;
    const field = await screen.findByLabelText('Date to view');
    await user.click(field);
    fireEvent.change(field, { target: { value: '2026-03-05' } });
    await user.click(await toggle());
    expect(await screen.findByLabelText('From')).toHaveValue('2026-03-05');
    const moves: string[] = [];
    const stop = router.subscribe(({ location }) => moves.push(location.key));
    release();
    await day();
    await user.keyboard('{Escape}');
    await closed();
    stop();
    // The date is the reader's own, and the timelapse adds nothing to it.
    expect(moves).toEqual([]);
    expect(router.state.location.search).toMatch(/as_of=2026-03-05/);
    await waitFor(() => {
      expect(screen.getByTestId('atlas-as-of')).toHaveTextContent('2026-03-05');
    });
  });

  it('leaves no control under the sheet to the keyboard, a refused date included', async () => {
    const { user, server } = setup();
    await waitFor(() => {
      expect(document.body).toHaveTextContent(/2 notes/);
    });
    server.onCall = (call) => {
      if (call.route === 'graph' && call.query.as_of === '2026-03-05') {
        throw new ApiError(400, 'invalid_argument', 'not that day', undefined, 'as_of');
      }
    };
    const field = await screen.findByLabelText('Date to view');
    await user.click(field);
    fireEvent.change(field, { target: { value: '2026-03-05' } });
    await user.click(screen.getByRole('button', { name: 'Compare' }));
    const dismiss = await screen.findByRole('button', { name: 'Dismiss' });
    await open(user);
    expect(dismiss.closest('[inert]')).not.toBeNull();
    const inSheet = await sheet();
    const main = document.querySelector('main');
    const free = [...(main?.querySelectorAll('button, input, select, a[href]') ?? [])].filter(
      (control) => !inSheet.contains(control) && !control.closest('[inert]'),
    );
    expect(free).toEqual([]);
  });

  it('closes when the reader goes elsewhere', async () => {
    const { user, router } = setup();
    await open(user);
    await router.navigate(`/atlas?vault=${encodeURIComponent(HARBOR)}`);
    await closed();
    expect(document.querySelector('main [inert]')).toBeNull();
    await router.navigate(-1);
    expect(await toggle()).toHaveAttribute('aria-expanded', 'false');
  });
});

/** The sheet over 2 to 16 February at twice the speed, with a canvas that records. */
async function openPainted() {
  withPath2D();
  const { ctx, calls } = recordingContext();
  const { user, server, client } = setup();
  await open(user);
  vi.spyOn(HTMLCanvasElement.prototype, 'clientWidth', 'get').mockReturnValue(400);
  vi.spyOn(HTMLCanvasElement.prototype, 'clientHeight', 'get').mockReturnValue(300);
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(ctx);
  // A new range mounts the map again, with a size and a context this time.
  await show(user, '2026-02-02', '2026-02-16');
  await user.selectOptions(await screen.findByLabelText('Speed'), '2');
  /** What each painting drew, in order: one ends where its dashes do. */
  const pictures = () => {
    const all: string[] = [];
    let picture: unknown[] = [];
    for (const { name, args, alpha } of calls) {
      if (name === 'setLineDash' && Array.isArray(args[0]) && args[0].length === 0) {
        all.push(JSON.stringify(picture));
        picture = [];
      } else picture.push([name, alpha, args]);
    }
    return all;
  };
  return { user, server, client, pictures };
}

describe('playing', () => {
  it('settles on the whole day when it is paused halfway through a change', async () => {
    const { user, pictures } = await openPainted();
    fireEvent.click(screen.getByRole('button', { name: 'Play' }));
    await waitFor(
      () => {
        expect(screen.getByTestId('timelapse-day')).toHaveTextContent('2026-02-16');
      },
      { timeout: 4_000, interval: 5 },
    );
    fireEvent.click(screen.getByRole('button', { name: 'Pause' }));
    const paused = pictures().at(-1);
    await user.click(screen.getByRole('button', { name: 'Show 2026-02-02' }));
    expect(pictures().at(-1)).not.toBe(paused);
    await user.click(screen.getByRole('button', { name: 'Show 2026-02-16' }));
    expect(pictures().at(-1)).toBe(paused);
  });

  it('never starts by itself, asks the server nothing, and pauses on a whole day', async () => {
    const { user, server, client } = setup();
    await open(user);
    const [asked, calls] = [server.calls.length, client.calls.length];
    expect(screen.getByRole('button', { name: 'Play' })).toBeVisible();
    await user.selectOptions(screen.getByLabelText('Speed'), '2');
    await user.click(screen.getByRole('button', { name: 'Play' }));
    const start = screen.getByTestId('timelapse-day').textContent;
    await waitFor(
      () => {
        expect(screen.getByTestId('timelapse-day')).not.toHaveTextContent(start);
      },
      { timeout: 3_000 },
    );
    await user.click(screen.getByRole('button', { name: 'Pause' }));
    const at = screen.getByTestId('timelapse-day').textContent;
    await new Promise((resolve) => setTimeout(resolve, 200));
    expect(screen.getByTestId('timelapse-day')).toHaveTextContent(at);
    expect(screen.getAllByRole('status').some((s) => s.textContent.startsWith(`${at}:`))).toBe(
      true,
    );
    expect(server.calls).toHaveLength(asked);
    expect(client.calls).toHaveLength(calls);
  });

  it('pauses when the reader reaches for what changed', async () => {
    const { user } = setup();
    await open(user);
    await user.click(screen.getByRole('button', { name: 'Show 2026-02-16' }));
    await user.click(screen.getByRole('button', { name: 'Play' }));
    screen.getByRole('button', { name: 'Evidence: Harbor refunds' }).focus();
    expect(await screen.findByRole('button', { name: 'Play' })).toBeVisible();
    expect(screen.getByTestId('timelapse-day')).toHaveTextContent('2026-02-16');
  });

  it('goes by the keyboard alone, and stops at both ends', async () => {
    const { user } = setup();
    await open(user);
    const slider = screen.getByRole('slider', { name: 'Day of the timelapse' });
    const last = Number(slider.getAttribute('max'));
    const [previous, next] = ['Previous day', 'Next day'].map((name) =>
      screen.getByRole('button', { name }),
    );
    screen.getByRole('button', { name: 'Play' }).focus();
    await user.tab();
    await user.tab();
    expect(next).toHaveFocus();
    await user.keyboard('{Enter}'.repeat(last + 2));
    expect(next).toHaveFocus();
    expect(slider).toHaveValue(String(last));
    expect(slider).toHaveAttribute('aria-valuetext', expect.stringMatching(/^2026-06-01, 2 notes/));
    await user.tab({ shift: true });
    expect(previous).toHaveFocus();
    await user.keyboard(' '.repeat(last + 2));
    expect(slider).toHaveValue('0');
  });

  it('takes the focus to the details of a day chosen from the list', async () => {
    const { user } = setup();
    await open(user);
    screen.getByRole('button', { name: 'Show 2026-02-16' }).focus();
    await user.keyboard('{Enter}');
    const details = () => screen.getByRole('heading', { name: 'Changed by 2026-02-16' });
    expect(details()).toHaveFocus();
    // Also when it is the day that is shown already.
    screen.getByRole('button', { name: 'Show 2026-02-16' }).focus();
    await user.keyboard('{Enter}');
    expect(details()).toHaveFocus();
  });

  it('announces the comparison that the reader chose', async () => {
    const { user } = setup();
    await open(user);
    await show(user, '2026-02-10', '2026-06-01');
    await user.click(await screen.findByRole('button', { name: 'Show 2026-06-01' }));
    const said = () =>
      screen.getAllByRole('status').find((s) => s.textContent.startsWith('2026-06-01:'))
        ?.textContent;
    expect(said()).toMatch(/No change in the counts\.$/);
    await user.selectOptions(
      screen.getByRole('combobox', { name: /^Compared with/ }),
      'the first day, 2026-02-10',
    );
    expect(said()).toMatch(/Since 2026-02-10: .*2 notes changed/);
  });

  it('names every link of a day in words, with and without a date', async () => {
    const { user } = setup();
    await open(user);
    await show(user, '2026-06-01', '2026-06-01');
    const first = within(await screen.findByRole('list', { name: 'Links of the first day' }));
    expect(first.getAllByRole('listitem').length).toBeGreaterThan(0);
    const undated = within(screen.getByRole('list', { name: 'Links with no date' }));
    expect(
      undated.getByText('Link: Harbor refunds → Harbor shipping (relates to), no date'),
    ).toBeVisible();
  });

  it.each([
    { reduce: false, says: 'grows a change in' },
    { reduce: true, says: 'shows whole days under reduced motion' },
  ])('$says', async ({ reduce }) => {
    vi.spyOn(window, 'matchMedia').mockImplementation(
      (query) =>
        ({
          matches: reduce && query.includes('reduced-motion'),
          media: query,
          addEventListener: () => undefined,
          removeEventListener: () => undefined,
        }) as unknown as MediaQueryList,
    );
    const { user, pictures } = await openPainted();
    const before = pictures().length;
    await user.click(screen.getByRole('button', { name: 'Play' }));
    await screen.findByRole('button', { name: 'Play' }, { timeout: 4_000 });
    const seen = new Set(pictures().slice(before));
    if (reduce) expect(seen.size).toBeLessThanOrEqual(2);
    else expect(seen.size).toBeGreaterThan(5);
  });
});

describe('what cannot be shown', () => {
  it('says so of a sparse year, and shows it', async () => {
    const vaults = {
      [HARBOR]: [{ path: 'a.md', title: 'Lone', lines: [{ id: 'a', date: '2026-01-10' }] }],
    };
    const { user } = setup(vaults, `/atlas?vault=${encodeURIComponent(HARBOR)}`);
    await open(user);
    await show(user, '2026-02-01', '2026-06-01');
    expect(await screen.findByText(/Nothing changed in this range/)).toBeVisible();
    expect(rows()).toHaveLength(2);
    await show(user, '2026-06-01', '2026-06-01');
    await waitFor(() => {
      expect(rows()).toHaveLength(1);
    });
    // One day has nothing to play.
    expect(screen.queryByRole('button', { name: 'Play' })).toBeNull();
    expect(screen.getByRole('button', { name: 'Evidence: Lone' })).toBeVisible();
  });

  it('does not name a vault or a note that the viewer cannot read', async () => {
    const vaults: SyntheticVaults = {
      ...HARBOR_VAULTS,
      'team/secret': [
        {
          path: 'plans/hidden.md',
          title: 'Hidden plan',
          lines: [{ id: 'h', written: '2026-02-05', date: '2026-02-05' }],
          relations: [{ name: 'relates_to', vault: HARBOR, note: REFUNDS }],
        },
      ],
      [HARBOR]: (HARBOR_VAULTS[HARBOR] ?? []).map((note) =>
        note.path === REFUNDS
          ? {
              ...note,
              relations: [{ name: 'relates_to', vault: 'team/secret', note: 'plans/hidden.md' }],
            }
          : note,
      ),
    };
    const { user } = setup(vaults, PLACE, [HARBOR]);
    await open(user);
    for (const reading of ['When lines apply', 'When written down']) {
      await user.selectOptions(screen.getByLabelText('Read time by'), reading);
      await user.click(screen.getByRole('button', { name: 'Show' }));
      await day();
      for (const button of screen.getAllByRole('button', { name: /^Show 2026/ })) {
        await user.click(button);
        expect(document.body.textContent).not.toMatch(/secret|hidden/i);
      }
    }
  });

  it('takes the days away when a vault closes, and shows the rest when asked', async () => {
    const { user, server } = setup(TWO, '/atlas');
    await open(user);
    expect(screen.getByRole('region', { name: 'Every day in words' })).toHaveTextContent('Gate');
    server.closed.add(YARD);
    publishMemoryChange('look');
    expect(await screen.findByText(/You can no longer read team\/yard/)).toBeVisible();
    expect(screen.queryByText(/Gate/)).toBeNull();
    await user.click(screen.getByRole('button', { name: 'Show' }));
    await day();
    expect(document.body).not.toHaveTextContent('Gate');
    expect(screen.getAllByText(/team\/yard is not shown/).length).toBeGreaterThan(0);
    // It is known by now: another look at the memory does not take the rest away.
    publishMemoryChange('look');
    await new Promise((resolve) => setTimeout(resolve, 1_300));
    expect(screen.getByTestId('timelapse-day')).toBeVisible();
  });

  it('takes them away too when the evidence finds the vault closed', async () => {
    const { user, server } = setup();
    await open(user);
    await user.click(screen.getByRole('button', { name: 'Show 2026-02-16' }));
    server.closed.add(HARBOR);
    await user.click(screen.getByRole('button', { name: 'Evidence: Harbor refunds' }));
    expect(await screen.findByText(/You can no longer read team\/harbor/)).toBeVisible();
    expect(within(await sheet()).queryByText(/Harbor refunds/)).toBeNull();
    // The evidence went with them: one Escape closes the sheet.
    await user.keyboard('{Escape}');
    await closed();
  });

  it('takes them away when a linked note is the first to be refused', async () => {
    const { user, server } = setup();
    await open(user);
    await user.click(screen.getByRole('button', { name: 'Show 2026-02-16' }));
    server.onCall = (call) => {
      if (call.route === 'read' && call.args.note === SHIPPING) server.closed.add(HARBOR);
    };
    await user.click(screen.getByRole('button', { name: 'Evidence: Harbor refunds' }));
    expect(await screen.findByText(/You can no longer read team\/harbor/)).toBeVisible();
    expect(within(await sheet()).queryByText(/Harbor refunds/)).toBeNull();
  });

  /** A timelapse in which a linked note is refused, and the look that follows is held. */
  async function refusedLink() {
    const { user, server, client } = setup();
    await open(user);
    await user.click(screen.getByRole('button', { name: 'Show 2026-02-16' }));
    let answer: () => void = () => undefined;
    const session = client.session.bind(client);
    client.session = () =>
      new Promise((resolve, reject) => {
        answer = () => {
          session().then(resolve, reject);
        };
      });
    // One note is gone, and the vault is still open.
    server.onCall = (call) => {
      if (call.route === 'read' && call.args.note === SHIPPING) {
        throw new ApiError(404, 'not_found', 'none');
      }
    };
    await user.click(screen.getByRole('button', { name: 'Evidence: Harbor refunds' }));
    expect(await screen.findByText('Asking what you may read')).toBeInTheDocument();
    expect(within(await sheet()).queryByRole('heading', { name: /Harbor refunds/ })).toBeNull();
    // jsdom does not take the focus from what is hidden, as a browser does.
    if (document.activeElement instanceof HTMLElement) document.activeElement.blur();
    return {
      user,
      server,
      answer: () => {
        answer();
      },
    };
  }

  it('keeps the days out of reach while a refusal is looked into, and the place in them', async () => {
    const { user, answer } = await refusedLink();
    answer();
    const heading = await screen.findByRole('heading', { name: 'Evidence: Harbor refunds' });
    expect(heading).toHaveFocus();
    expect(await screen.findByText(/1 linked note could not be read/)).toBeVisible();
    await user.keyboard('{Escape}');
    expect(await day()).toHaveTextContent('2026-02-16');
  });

  it('puts the focus on the sheet when the evidence was closed meanwhile', async () => {
    const { user, answer } = await refusedLink();
    await user.keyboard('{Escape}');
    if (document.activeElement instanceof HTMLElement) document.activeElement.blur();
    answer();
    await waitFor(() => {
      expect(screen.getByTestId('timelapse-day')).toBeVisible();
    });
    expect(screen.getByRole('heading', { name: 'Timelapse' })).toHaveFocus();
  });

  it('hears a refusal that comes after the reader went back to the days', async () => {
    const { user, server } = setup();
    await open(user);
    await user.click(screen.getByRole('button', { name: 'Show 2026-02-16' }));
    let release: () => void = () => undefined;
    const held = new Promise<void>((resolve) => {
      release = resolve;
    });
    server.onCall = (call) =>
      call.route === 'read' && call.args.note === SHIPPING ? held : undefined;
    await user.click(screen.getByRole('button', { name: 'Evidence: Harbor refunds' }));
    await waitFor(() => {
      expect(server.calls.some((c) => c.route === 'read' && c.args.note === SHIPPING)).toBe(true);
    });
    await user.keyboard('{Escape}');
    expect(screen.getByTestId('timelapse-day')).toBeVisible();
    server.closed.add(HARBOR);
    release();
    expect(await screen.findByText(/You can no longer read team\/harbor/)).toBeVisible();
    expect(screen.queryByTestId('timelapse-day')).toBeNull();
  });

  it('takes a closed vault from the days on screen, whichever question the news came for', async () => {
    const { user, server, client } = setup(TWO, '/atlas');
    await open(user);
    // The first look at the session is answered only after the next range is on screen.
    const answer = client.session.bind(client);
    const late: Array<() => void> = [];
    client.session = () =>
      new Promise((resolve, reject) => {
        late.push(() => {
          answer().then(resolve, reject);
        });
      });
    publishMemoryChange('look');
    await waitFor(
      () => {
        expect(late).toHaveLength(1);
      },
      { timeout: 3_000 },
    );
    client.session = answer;
    await show(user, '2026-04-01', '2026-06-01');
    await day();
    expect(screen.getByRole('region', { name: 'Every day in words' })).toHaveTextContent('Gate');
    // It is older than what the server said since, so the server is asked once more.
    server.closed.add(YARD);
    late[0]?.();
    expect(await screen.findByText(/You can no longer read team\/yard/)).toBeVisible();
    expect(screen.queryByText(/Gate/)).toBeNull();
  });

  it.each(['the closure', 'the older answer'])(
    'shows no day of a vault that closes between two ranges, when %s comes first',
    async (first) => {
      const { user, server, client } = setup(TWO, '/atlas');
      await open(user);
      const session = client.session.bind(client);
      const out: Array<{ take: () => void; give: () => void }> = [];
      client.session = () =>
        new Promise((resolve, reject) => {
          let answer: ReturnType<typeof session> | undefined;
          out.push({
            // The server takes the look here, and its answer arrives later.
            take: () => {
              answer = session();
            },
            give: () => void answer?.then(resolve, reject),
          });
        });
      await show(user, '2026-03-01', '2026-06-01');
      await show(user, '2026-04-01', '2026-06-01');
      expect(out).toHaveLength(2);
      out[1]?.take();
      server.closed.add(YARD);
      out[0]?.take();
      const hidden = () => {
        for (const text of screen.queryAllByText(/Gate/)) expect(text).not.toBeVisible();
        const shown = screen.queryByTestId('timelapse-day');
        if (shown) expect(shown).not.toBeVisible();
      };
      if (first === 'the closure') {
        out[0]?.give();
        await waitFor(() => {
          expect(out).toHaveLength(3);
        });
        hidden();
        out[1]?.give();
      } else {
        out[1]?.give();
        expect(await day()).toBeVisible();
        expect(screen.getByRole('region', { name: 'Every day in words' })).toHaveTextContent(
          'Gate',
        );
        out[0]?.give();
        await waitFor(() => {
          expect(out).toHaveLength(3);
        });
      }
      await new Promise((resolve) => setTimeout(resolve, 200));
      hidden();
      out[2]?.take();
      out[2]?.give();
      expect(await screen.findByText(/You can no longer read team\/yard/)).toBeVisible();
      expect(document.body).not.toHaveTextContent('Gate');
      expect(out).toHaveLength(3);
    },
  );

  it('moves the focus to the sheet when the days that held it go', async () => {
    const { user, server } = setup(TWO, '/atlas');
    await open(user);
    screen.getByRole('slider', { name: 'Day of the timelapse' }).focus();
    server.closed.add(YARD);
    publishMemoryChange('look');
    await screen.findByText(/You can no longer read team\/yard/, {}, { timeout: 3_000 });
    expect(screen.getByRole('heading', { name: 'Timelapse' })).toHaveFocus();
  });

  it('leaves the focus where it is outside the days that go', async () => {
    const { user, server } = setup(TWO, '/atlas');
    await open(user);
    // It was in the days before.
    screen.getByRole('slider', { name: 'Day of the timelapse' }).focus();
    screen.getByLabelText('From').focus();
    server.closed.add(YARD);
    publishMemoryChange('look');
    await screen.findByText(/You can no longer read team\/yard/, {}, { timeout: 3_000 });
    expect(screen.getByLabelText('From')).toHaveFocus();
  });

  it('gives the focus to nothing when it was on nothing', async () => {
    const { user, server } = setup(TWO, '/atlas');
    await open(user);
    if (document.activeElement instanceof HTMLElement) document.activeElement.blur();
    server.closed.add(YARD);
    publishMemoryChange('look');
    await screen.findByText(/You can no longer read team\/yard/, {}, { timeout: 3_000 });
    expect(document.body).toHaveFocus();
  });

  it('moves the focus to the sheet when the days go while they are held back', async () => {
    const { server, answer } = await refusedLink();
    server.closed.add(HARBOR);
    answer();
    await screen.findByText(/You can no longer read team\/harbor/);
    expect(screen.getByRole('heading', { name: 'Timelapse' })).toHaveFocus();
  });

  it('does not play on while the days are held back, and comes back to the whole day', async () => {
    const { user, server, client, pictures } = await openPainted();
    // Days are left after the one it stops on.
    await show(user, '2026-02-02', '2026-06-01');
    await user.click(await screen.findByRole('button', { name: 'Show 2026-02-16' }));
    const whole = pictures().at(-1);
    await user.click(screen.getByRole('button', { name: 'Show 2026-02-02' }));
    let refuse: () => void = () => undefined;
    const held = new Promise<void>((_, reject) => {
      refuse = () => {
        reject(new ApiError(404, 'not_found', 'none'));
      };
    });
    server.onCall = (call) =>
      call.route === 'read' && call.args.note === SHIPPING ? held : undefined;
    await user.click(screen.getByRole('button', { name: 'Evidence: Harbor refunds' }));
    await waitFor(() => {
      expect(server.calls.some((c) => c.route === 'read' && c.args.note === SHIPPING)).toBe(true);
    });
    await user.keyboard('{Escape}');
    let answer: () => void = () => undefined;
    const session = client.session.bind(client);
    client.session = () =>
      new Promise((resolve, reject) => {
        answer = () => {
          session().then(resolve, reject);
        };
      });
    await user.click(screen.getByRole('button', { name: 'Play' }));
    // Halfway through the change of the 16th.
    await waitFor(
      () => {
        expect(screen.getByTestId('timelapse-day')).toHaveTextContent('2026-02-16');
      },
      { timeout: 4_000, interval: 5 },
    );
    expect(pictures().at(-1)).not.toBe(whole);
    refuse();
    await screen.findByText('Asking what you may read');
    // Longer than a day takes.
    await new Promise((resolve) => setTimeout(resolve, STEP_MS + 600));
    answer();
    await waitFor(() => {
      expect(screen.getByTestId('timelapse-day')).toBeVisible();
    });
    expect(screen.getByTestId('timelapse-day')).toHaveTextContent('2026-02-16');
    expect(screen.getByRole('button', { name: 'Play' })).toBeVisible();
    await new Promise((resolve) => setTimeout(resolve, 300));
    expect(screen.getByTestId('timelapse-day')).toHaveTextContent('2026-02-16');
    expect(pictures().at(-1)).toBe(whole);
  });

  it('shows no day before the server has said what may be read', async () => {
    const { user, client } = setup();
    await toggle();
    let answer: () => void = () => undefined;
    const session = client.session.bind(client);
    client.session = () =>
      new Promise((resolve, reject) => {
        answer = () => {
          session().then(resolve, reject);
        };
      });
    await user.click(await toggle());
    await new Promise((resolve) => setTimeout(resolve, 200));
    expect(screen.queryByTestId('timelapse-day')).toBeNull();
    answer();
    await day();
  });

  it('says why a range is none, and asks nothing', async () => {
    const { user, server } = setup();
    await open(user);
    const asked = server.calls.length;
    await show(user, '2026-05-01', '2026-04-01');
    expect(await screen.findByText('The first day is after the last.')).toBeVisible();
    expect(screen.getByLabelText('From')).toBeInvalid();
    expect(server.calls).toHaveLength(asked);
  });

  it('says that the server asked for time, and shows what came before', async () => {
    const { user, server } = setup();
    await toggle();
    await waitFor(() => {
      expect(document.body).toHaveTextContent(/2 notes/);
    });
    let n = 0;
    server.onCall = () => {
      n += 1;
      if (n > 4) throw new ApiError(429, 'refused', 'slow down', undefined, undefined, 7);
    };
    await user.click(await toggle());
    expect(await screen.findByText(/choose Show again after 7 seconds/)).toBeVisible();
    expect(screen.getAllByText(/the server asked for time/).length).toBeGreaterThan(0);
  });
});

describe('a change of dates', () => {
  it('cancels the reading on its way, whose days never show', async () => {
    const { user, server } = setup();
    await open(user);
    let release: () => void = () => undefined;
    const held = new Promise<void>((resolve) => {
      release = resolve;
    });
    server.onCall = () => held;
    await show(user, '2026-02-01', '2026-02-10');
    await waitFor(() => {
      expect(screen.getByText('Reading the days')).toBeInTheDocument();
    });
    const before = server.cancelled;
    server.onCall = () => undefined;
    await show(user, '2026-03-01', '2026-06-01');
    await day();
    expect(server.cancelled).toBeGreaterThan(before);
    release();
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(screen.getByTestId('timelapse-day')).toHaveTextContent('2026-03-01');
    expect(screen.getByText(/2026-03-01 to 2026-06-01/)).toBeVisible();
    expect(rows().some((row) => row.includes('2026-02'))).toBe(false);
  });

  it('leaves no call for evidence behind a close', async () => {
    const { user, server } = setup();
    await open(user);
    await user.click(screen.getByRole('button', { name: 'Show 2026-02-16' }));
    server.onCall = () => new Promise(() => undefined);
    const before = { calls: server.calls.length, cancelled: server.cancelled };
    await user.click(screen.getByRole('button', { name: 'Evidence: Harbor refunds' }));
    const asked = server.calls.length - before.calls;
    expect(asked).toBeGreaterThan(0);
    await user.click(screen.getByRole('button', { name: 'Close the timelapse' }));
    await closed();
    await waitFor(() => {
      expect(server.cancelled - before.cancelled).toBe(asked);
    });
  });

  it('is cancelled by a close', async () => {
    const { user, server } = setup();
    await waitFor(() => {
      expect(document.body).toHaveTextContent(/2 notes/);
    });
    server.onCall = () => new Promise(() => undefined);
    await user.click(await toggle());
    await waitFor(() => {
      expect(screen.getByText('Reading the days')).toBeInTheDocument();
    });
    const before = server.cancelled;
    await user.keyboard('{Escape}');
    await closed();
    await waitFor(() => {
      expect(server.cancelled).toBeGreaterThan(before);
    });
  });
});

it('shows a large vault, with a few of its notes until more are asked for', async () => {
  const vaults = { [YARD]: fleet(600) };
  const { user, server } = setup(vaults, `/atlas?vault=${encodeURIComponent(YARD)}`);
  await user.click(await toggle());
  await screen.findByTestId('timelapse-day', undefined, { timeout: 20_000 });
  expect(server.calls.length).toBeLessThan(200);
  await user.click(screen.getByRole('button', { name: 'Next day' }));
  const list = screen.getByRole('list', { name: 'Notes that changed' });
  expect(within(list).getAllByRole('listitem')).toHaveLength(12);
  await user.click(screen.getByRole('button', { name: /^Show \d+ more notes?$/ }));
  const items = within(list).getAllByRole('listitem');
  expect(items.length).toBeGreaterThan(12);
  expect(items[12]).toHaveFocus();
  expect(screen.getAllByText(/Choose a shorter range/).length).toBeGreaterThan(0);
}, 30_000);
