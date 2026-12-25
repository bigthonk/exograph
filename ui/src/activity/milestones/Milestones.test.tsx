import { act, fireEvent, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { StrictMode, type ReactElement } from 'react';
import { MemoryRouter } from 'react-router';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { Example } from './Example';
import { all, handoff, HARBOR, line, note, NOW, SESSION, VAULT } from './fixture';
import { Milestones, type MilestonesProps } from './index';
import { readMemory, resetMemory, STORAGE_KEY, updateMemory, viewerKey } from './memory';

const HANDOFF = 'First verified handoff on record';
const CONNECTION = 'First connection across distant periods on record';
const CONFLICT = 'First resolved conflict on record';

const page = (element: ReactElement) => (
  <StrictMode>
    <MemoryRouter>{element}</MemoryRouter>
  </StrictMode>
);
const view = (props: Partial<MilestonesProps> = {}) =>
  page(<Milestones session={SESSION} history={HARBOR} now={NOW} {...props} />);
const visit = (props: Partial<MilestonesProps> = {}) => render(view(props));
const card = () => screen.queryByRole('article');
const open = () => userEvent.click(screen.getByText('History, depth and choices'));
const button = (name: string | RegExp) => screen.getByRole('button', { name });

let visibility: DocumentVisibilityState = 'visible';
function setVisibility(state: DocumentVisibilityState) {
  visibility = state;
  vi.spyOn(document, 'visibilityState', 'get').mockImplementation(() => visibility);
  act(() => {
    document.dispatchEvent(new Event('visibilitychange'));
  });
}

afterEach(() => {
  vi.restoreAllMocks();
  resetMemory();
});

describe('a milestone nobody asked for', () => {
  it('is one card, with its day, why it counts, how far it reaches and its lines', () => {
    visit();
    const article = screen.getByRole('article', { name: HANDOFF });
    expect(within(article).getByText('2026-06-01')).toBeInTheDocument();
    expect(article).toHaveTextContent('scout wrote a line, and juno cited it');
    expect(article).toHaveTextContent('earlier ones may have existed');
    expect(
      within(article)
        .getAllByRole('link')
        .map((a) => a.getAttribute('href')),
    ).toEqual([
      '/inspect?vault=team%2Fharbor&note=research%2FTides.md&line=t1',
      '/inspect?vault=team%2Fharbor&note=decisions%2FRefunds.md&line=r2',
    ]);
    expect(screen.getByRole('status')).toHaveTextContent(`Milestone reached: ${HANDOFF}`);
    // It takes no focus from what the person was doing.
    expect(document.body).toHaveFocus();
  });

  it('is shown once, one a visit, then none', () => {
    const seen: Array<string | null> = [];
    for (let i = 0; i < 5; i += 1) {
      const { unmount } = visit();
      seen.push(card()?.querySelector('h3')?.textContent ?? null);
      unmount();
    }
    expect(seen).toEqual([HANDOFF, CONNECTION, CONFLICT, '3 years of history kept', null]);
  });

  it('goes when dismissed, brings no other, and hands the focus on', async () => {
    visit();
    button('Dismiss').focus();
    await userEvent.keyboard('{Enter}');
    expect(card()).toBeNull();
    expect(screen.getByText('History, depth and choices')).toHaveFocus();
  });

  it('is another matter for another viewer and another scope', () => {
    const { rerender } = visit();
    expect(card()).toHaveTextContent(HANDOFF);
    const bob = {
      ...SESSION,
      caller: { ...SESSION.caller, actor: 'person:bob', chain: ['person:bob'] },
    };
    rerender(view({ session: bob }));
    expect(card()).toHaveTextContent(HANDOFF);
    rerender(view({ history: { ...HARBOR, scope: { vault: VAULT, folder: 'decisions' } } }));
    expect(card()).toHaveTextContent(HANDOFF);
    rerender(view());
    expect(card()).toHaveTextContent(CONNECTION);
  });

  it('waits until everything was read, and is not spent before', () => {
    const { rerender } = visit({
      history: { ...HARBOR, notes: { ...HARBOR.notes, complete: false } },
    });
    expect(card()).toBeNull();
    expect(window.localStorage.getItem(STORAGE_KEY)).toBeNull();
    rerender(view());
    expect(card()).toHaveTextContent(HANDOFF);
  });

  it('waits for a tab in the background, and is not shown there after another tab showed it', () => {
    setVisibility('hidden');
    visit();
    expect(card()).toBeNull();
    const shown = { '["team/harbor",null]': { handoff: 0, connection: 0, conflict: 0 } };
    const stored = { v: 1, viewers: { [viewerKey(SESSION)]: { shown } } };
    act(() => {
      window.localStorage.setItem(STORAGE_KEY, JSON.stringify(stored));
      fireEvent(window, new StorageEvent('storage', { key: STORAGE_KEY }));
    });
    setVisibility('visible');
    expect(card()).toHaveTextContent('3 years of history kept');
  });

  it('leaves the page when its vault goes out of reach', () => {
    const { rerender, container } = visit();
    rerender(view({ session: { ...SESSION, vaults: { read: [], write: [] } } }));
    expect(card()).toBeNull();
    expect(container).not.toHaveTextContent(/Tides|scout|juno/);
  });

  it('leaves for good when the history is no longer whole, or was out of reach', () => {
    const part = { ...HARBOR, notes: { ...HARBOR.notes, complete: false } };
    const none = { ...SESSION, vaults: { read: [], write: [] } };
    for (const change of [{ history: part }, { session: none }]) {
      window.localStorage.clear();
      const { rerender, unmount } = visit();
      expect(card()).toHaveTextContent(HANDOFF);
      rerender(view(change));
      expect(card()).toBeNull();
      rerender(view());
      expect(card()).toBeNull();
      unmount();
    }
  });

  it('gives no place to another one when its lines go out of reach', () => {
    const theirs = 'team/pier';
    const early = {
      ...handoff(['Rope.md', 'p'], ['decisions/Refunds.md', 'r2'], '2026-06-01T08:00:00Z'),
      source: { vault: theirs, note: 'Rope.md', line: 'p' },
    };
    const history = {
      ...HARBOR,
      notes: all(
        ...HARBOR.notes.records,
        note('Rope.md', [line('p', '2026-05-01', { by: 'scout' })], theirs),
      ),
      handoffs: all(early, ...(HARBOR.handoffs?.records ?? [])),
    };
    const wide = { ...SESSION, vaults: { read: [VAULT, theirs], write: [] } };
    const { rerender } = visit({ session: wide, history });
    expect(card()).toHaveTextContent('Rope.md');
    rerender(view({ history }));
    expect(card()).toBeNull();
  });

  it('is spent by a look at it before everything was read', async () => {
    // The others were shown before, so a card that comes by itself can only be this one.
    updateMemory(viewerKey(SESSION), (m) => ({
      ...m,
      shown: { '["team/harbor",null]': { connection: 0, conflict: 0, years: 3 } },
    }));
    const part = { ...HARBOR, notes: { ...HARBOR.notes, complete: false } };
    const first = visit({ history: part });
    expect(card()).toBeNull();
    await open();
    await userEvent.click(button('Show: Earliest verified handoff found so far'));
    expect(card()).toHaveTextContent('Earliest verified handoff found so far');
    await userEvent.click(button('Dismiss'));
    first.unmount();
    visit();
    expect(card()).toBeNull();
    await open();
    await userEvent.click(button(`Show again: ${HANDOFF}`));
    expect(card()).toHaveTextContent(HANDOFF);
  });

  it('is not spent by a tab in the background, before or after everything was read', async () => {
    const part = { ...HARBOR, notes: { ...HARBOR.notes, complete: false } };
    const { rerender } = visit({ history: part });
    await open();
    setVisibility('hidden');
    await userEvent.click(button('Show: Earliest verified handoff found so far'));
    expect(window.localStorage.getItem(STORAGE_KEY)).toBeNull();
    rerender(view());
    expect(card()).toHaveTextContent(HANDOFF);
    expect(window.localStorage.getItem(STORAGE_KEY)).toBeNull();
    setVisibility('visible');
    expect(readMemory(viewerKey(SESSION)).shown).toEqual({
      '["team/harbor",null]': { handoff: 0 },
    });
  });

  it('counts what happened since the last visit once it is read', () => {
    const before = new Date('2026-06-01T15:00:00Z');
    const { rerender } = visit({ now: before });
    expect(card()).toHaveTextContent(CONNECTION);
    const scope = { vault: VAULT, folder: 'decisions' };
    rerender(view({ history: { ...HARBOR, scope }, now: new Date('2026-06-01T16:00:00Z') }));
    expect(card()).toHaveTextContent(HANDOFF);
  });

  it('can show an earlier year again, which does not bring back a later one', async () => {
    updateMemory(viewerKey(SESSION), (m) => ({
      ...m,
      shown: { '["team/harbor",null]': { connection: 0, handoff: 0, conflict: 0, years: 3 } },
    }));
    const first = visit();
    expect(card()).toBeNull();
    await open();
    await userEvent.click(button('Show again: 1 year of history kept'));
    expect(card()).toHaveTextContent('1 year of history kept');
    first.unmount();
    visit();
    expect(card()).toBeNull();
  });

  it('is not shown again when its date moves or its level falls', () => {
    for (let i = 0; i < 4; i += 1) visit().unmount();
    const late = note('z.md', [line('z', '2023-01-02')]);
    const { unmount } = visit({
      history: { ...HARBOR, notes: all(...HARBOR.notes.records, late) },
    });
    expect(card()).toBeNull();
    unmount();
    const [, ...rest] = HARBOR.notes.records;
    visit({ history: { ...HARBOR, notes: all(...rest) } });
    expect(card()).toBeNull();
  });
});

describe('the choices', () => {
  it('stop every card on this and later visits, and keep the list', async () => {
    const first = visit();
    await userEvent.click(button('Stop showing milestones'));
    expect(card()).toBeNull();
    expect(screen.getByRole('status')).toHaveTextContent('no longer appear by themselves');
    first.unmount();
    const second = visit();
    expect(card()).toBeNull();
    await open();
    const box = screen.getByRole('checkbox', { name: /Show a new milestone once/ });
    expect(box).not.toBeChecked();
    expect(
      within(screen.getByRole('list', { name: 'Milestones on record' })).getAllByRole('button'),
    ).toHaveLength(6);
    await userEvent.click(box);
    expect(card()).toBeNull();
    second.unmount();
    visit();
    expect(card()).toHaveTextContent(CONNECTION);
  });

  it('mark sizes only for a viewer who asks', async () => {
    const notes = Array.from({ length: 25 }, (_, i) =>
      note(`n${String(i)}.md`, [line(`l${String(i)}`, '2026-12-01')]),
    );
    visit({ history: { ...HARBOR, notes: all(...notes) } });
    expect(screen.queryByText('25 notes kept')).not.toBeInTheDocument();
    await open();
    await userEvent.click(screen.getByRole('checkbox', { name: /how many notes are kept/ }));
    expect(screen.getAllByText('25 notes kept').length).toBeGreaterThan(0);
    expect(readMemory(viewerKey(SESSION)).sizes).toBe(true);
  });
});

describe('the list', () => {
  it('shows a milestone again on request, and gives the focus back', async () => {
    visit().unmount();
    visit();
    await open();
    const again = button(`Show again: ${HANDOFF}`);
    again.focus();
    await userEvent.keyboard('{Enter}');
    expect(screen.getByRole('heading', { name: HANDOFF })).toHaveFocus();
    await userEvent.click(button('Dismiss'));
    expect(card()).toBeNull();
    expect(again).toHaveFocus();
    await userEvent.keyboard('{Enter}');
    expect(screen.getByRole('heading', { name: HANDOFF })).toHaveFocus();
  });

  it('works with milestones off, and counts as having been shown', async () => {
    const off = { v: 1, viewers: { [viewerKey(SESSION)]: { off: true } } };
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(off));
    visit();
    await open();
    await userEvent.click(button(`Show: ${CONFLICT}`));
    expect(card()).toHaveTextContent('What settled it');
    expect(button(`Show again: ${CONFLICT}`)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Stop showing milestones' })).toBeNull();
  });

  it('names no target when there is nothing, and says what was not looked at', async () => {
    visit({ history: { scope: HARBOR.scope, notes: all() } });
    await open();
    expect(screen.getByText('Nothing to mark in what was read here.')).toBeInTheDocument();
    expect(screen.getByText(/Links between notes were not looked at/)).toBeInTheDocument();
  });

  it('shows the depth of each topic, with an explanation and lines for each measure', async () => {
    render(page(<Example />));
    await open();
    const topic = screen.getByRole('heading', { name: 'decisions' }).closest('li');
    if (!topic) throw new Error('no topic');
    expect(
      within(topic)
        .getAllByRole('term')
        .map((t) => t.textContent),
    ).toEqual(['What it rests on', 'Over how long', 'Still open']);
    expect(topic).toHaveTextContent('Months without any are not held against the topic.');
    expect(within(topic).getAllByText(/Lines behind this/)).toHaveLength(3);
  });
});
