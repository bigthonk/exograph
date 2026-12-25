import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router';
import { describe, expect, it } from 'vitest';

import { Example } from './Example';
import { BERTH, HARBOR, SINCE, UNTIL, emptyInput, inputOf, readCall } from './fixture';
import { ActivityValue } from './index';
import type { ValueInput } from './types';
import { CITED, LISTED } from './ValueRecords';
import { WORDS } from './words';

function show(input: ValueInput) {
  return render(<ActivityValue input={input} />, { wrapper: MemoryRouter });
}

function card(name: string): HTMLElement {
  return screen.getByRole('article', { name });
}

describe('the value view', () => {
  it('shows each number with its event, its denominator and the window', () => {
    render(<Example />, { wrapper: MemoryRouter });
    const recalled = card('Memories recalled');
    expect(recalled).toHaveTextContent(`2 of 3 ${WORDS.recalled.of}`);
    expect(recalled).toHaveTextContent(WORDS.recalled.counts);
    expect(within(recalled).getByText('Complete')).toBeVisible();
    const region = screen.getByRole('region', { name: 'What memory was used for' });
    const times = [...region.querySelectorAll('time')].map((t) => t.dateTime);
    expect(times).toEqual([SINCE, UNTIL]);
    expect(region).toHaveTextContent('they do not add up to a score');
    expect(region).not.toHaveTextContent('%');
  });

  it('opens the records by keyboard, with a link to each line', async () => {
    const user = userEvent.setup();
    render(<Example />, { wrapper: MemoryRouter });
    const reused = card('Reused across sessions');
    const button = within(reused).getByRole('button', { name: /Show the records/ });
    expect(button).toHaveAttribute('aria-expanded', 'false');
    expect(within(reused).queryByRole('link')).toBeNull();
    button.focus();
    await user.keyboard('{Enter}');
    expect(button).toHaveAttribute('aria-expanded', 'true');
    expect(button).toHaveFocus();
    expect(within(reused).getByRole('heading', { name: 'Counted (3)' })).toBeVisible();
    const memory = within(reused).getByRole('link', { name: /^Tankers berth at the north quay/ });
    expect(memory).toHaveAttribute(
      'href',
      `/inspect?vault=team%2Fharbor&note=rules%2Fberths.md&line=${BERTH.line_id}`,
    );
    await user.keyboard('{Enter}');
    expect(within(reused).queryByRole('link')).toBeNull();
  });

  it('says why a value is unavailable, and gives no zero for it', () => {
    show({ ...HARBOR, calls: { state: 'unread', why: 'unsupported' } });
    const recalled = card('Memories recalled');
    expect(recalled).toHaveTextContent('Not known');
    expect(recalled).toHaveTextContent('This server does not give the tool calls.');
    expect(recalled).not.toHaveTextContent('0');
    expect(within(recalled).queryByRole('button')).toBeNull();
    const avoided = card('Explanations avoided');
    expect(within(avoided).getByText('Unavailable')).toBeVisible();
    expect(avoided).toHaveTextContent('Nobody confirmed one in this window');
  });

  it('tells an empty window from an incomplete reading', () => {
    const { unmount } = show(emptyInput());
    expect(card('Memories recalled')).toHaveTextContent('None in this window');
    unmount();
    const base = emptyInput();
    show({ ...base, calls: { ...base.calls, gaps: ['more'] } as ValueInput['calls'] });
    const recalled = card('Memories recalled');
    expect(recalled).toHaveTextContent('None found so far');
    expect(within(recalled).getByText('Incomplete')).toBeVisible();
    expect(recalled).toHaveTextContent('The tool calls were not read to the end.');
  });

  it('labels an estimate, and says what it rests on', async () => {
    const user = userEvent.setup();
    show({
      ...HARBOR,
      counterfactual: {
        name: 'Harbour handoffs',
        sessions: 40,
        validated: { by: 'person:ada', on: '2026-02-01' },
        perReuse: { low: 0.4, high: 0.8 },
      },
    });
    const avoided = card('Explanations avoided');
    expect(within(avoided).getByText('Estimate')).toBeVisible();
    expect(avoided).toHaveTextContent('About 1 to 3, from a checked comparison');
    await user.click(within(avoided).getByRole('button'));
    expect(avoided).toHaveTextContent('checked by ada on 2026-02-01');
  });

  it('shows long lists in parts, and moves the focus to what came', async () => {
    const user = userEvent.setup();
    const calls = Array.from({ length: LISTED + 2 }, (_, i) =>
      readCall(i + 1, `note-${String(i).padStart(2, '0')}.md`),
    );
    for (let i = 0; i < CITED + 1; i += 1) {
      calls.push(readCall(100 + i, 'note-00.md', { session: `session-${String(i)}` }));
    }
    // A caller may have no words for a note: its path names it then.
    render(<ActivityValue input={inputOf({ calls })} wordsOf={() => ''} />, {
      wrapper: MemoryRouter,
    });
    const recalled = card('Memories recalled');
    await user.click(within(recalled).getByRole('button'));
    expect(within(recalled).getAllByRole('link')).toHaveLength(LISTED);
    await user.click(
      within(recalled).getByRole('button', { name: 'Show more of Counted, 2 left' }),
    );
    expect(within(recalled).getAllByRole('link')).toHaveLength(LISTED + 2);
    expect(document.activeElement?.tagName).toBe('LI');
    expect(document.activeElement).toHaveTextContent(new RegExp(`^note-${String(LISTED)}\\.md`));
    await user.click(
      within(recalled).getByRole('button', {
        name: 'Show more of the records of note-00.md, 2 left',
      }),
    );
    expect(document.activeElement).toHaveTextContent(
      new RegExp(`^Call [0-9]+: read in session session-${String(CITED - 1)}`),
    );
  });
});
