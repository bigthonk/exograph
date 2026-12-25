import { useLayoutEffect, useRef } from 'react';
import { act, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { inspectHref } from '../../provenance';
import type { Gap } from '../load';
import { excludeTopic, forgetChoices, includeTopic, updateChoices } from './choices';
// As another folder imports it (README.md, "Use it").
import { ThemesPanel, type Checklist, type ThemesPanelProps } from './index';
import { DAY, LOOP, SESSIONS, VAULT, VIEWER, idOf, reading, type Line } from './testing';

const GOAL = '[goal] Harvest without hired pickers #stated (by:noor 2026-03-01)';
const QUESTION =
  '[question] Which pump survives salty water? #stated (by:noor 2026-03-01) (unsourced - owner fiat, a call)';
const RUSTED: Line =
  '[fact] Pump A rusted in salty water #stated (by:scout 2026-03-02) src:[[Test 1]] (2026-03-02)';
const HUNCH: Line = '[fact] Bronze pumps like salty water #hunch (by:scout 2026-03-02)';
const FULL = reading({ ...SESSIONS, ...LOOP, Plans: [GOAL, QUESTION, RUSTED, HUNCH] });

const panel = (props: Partial<ThemesPanelProps> = {}) => (
  <MemoryRouter>
    <ThemesPanel loaded={FULL} viewer={VIEWER} day={DAY} {...props} />
  </MemoryRouter>
);
const show = (props: Partial<ThemesPanelProps> = {}) => render(panel(props));
const topics = () => screen.getByRole('list', { name: 'Topics that keep coming back' });
const card = (name: string) => screen.getByRole('article', { name });

afterEach(() => {
  forgetChoices(VIEWER.actor);
  forgetChoices('person:noor');
});

/** A control that takes the focus when it appears. */
function Field() {
  const field = useRef<HTMLInputElement>(null);
  useLayoutEffect(() => field.current?.focus(), []);
  return <input ref={field} aria-label="Name" />;
}

describe('what the panel shows', () => {
  it('a theme with its count, its sources and a link to each line', () => {
    show();
    const frost = within(card('frost'));
    expect(
      frost.getByText(
        'On 4 separate days from 2026-02-02 to 2026-03-05, from 4 separate sources. 4 lines have “frost”.',
      ),
    ).toBeVisible();
    expect(frost.getByText(/Cites “Session 2026-03-05”\./)).toBeVisible();
    expect(frost.getByText(/A person’s own words, citing no source\./)).toBeVisible();
    expect(
      frost.getByRole('link', { name: 'The insurer does not pay for frost damage' }),
    ).toHaveAttribute(
      'href',
      inspectHref({ vault: VAULT, note: 'notes/Budget.md', line: idOf('Budget', 2) }),
    );
    // The oldest source is behind a disclosure, not left out.
    expect(frost.getByText('1 earlier source')).toBeVisible();
    expect(within(topics()).getAllByRole('article')).toHaveLength(1);
    expect(screen.getByText('2 lines written again and again, counted once')).toBeVisible();
  });

  it('missing material and thin evidence under headings of their own', () => {
    show();
    const missing = within(screen.getByRole('list', { name: 'Missing material' }));
    expect(missing.getByText(/A goal in “Plans”\. No line in this project’s notes/)).toBeVisible();
    const thin = within(screen.getByRole('list', { name: 'Too few sources' }));
    expect(
      thin.getByText(
        'An open question in “Plans”. Lines that count come from 1 of the 2 separate sources it needs.',
      ),
    ).toBeVisible();
    expect(
      thin.getByText('Looked for lines with at least 2 of the words pump, survives, salty, water.'),
    ).toBeVisible();
    expect(thin.getByText(/Does not count: it is a hunch\./)).toBeVisible();
    expect(screen.queryByRole('list', { name: 'Stale evidence' })).toBeNull();
  });

  it('every line of a source, and the one that is newer than its last source', async () => {
    const user = userEvent.setup();
    const later = '[idea] Frost candles #stated (by:scout 2026-03-09) src:[[Session 2026-02-02]]';
    show({ loaded: reading({ ...SESSIONS, Later: [later] }) });
    const frost = within(card('frost'));
    expect(frost.getByText(/The newest of them is from 2026-03-09/)).toBeVisible();
    await user.click(frost.getByText('1 earlier source'));
    await user.click(frost.getByText('1 later line from the same'));
    expect(frost.getByRole('link', { name: 'Frost candles' })).toBeVisible();
  });

  it('stale evidence, with why it does not count', () => {
    const lost = '[fact] Pumps in salty water rust #stated (by:scout 2026-03-02) src:[[Lost test]]';
    show({ loaded: reading({ Plans: [QUESTION, lost] }) });
    const stale = within(screen.getByRole('list', { name: 'Stale evidence' }));
    expect(stale.getByText(/One line is about it, and it does not count today\./)).toBeVisible();
    expect(stale.getByText(/Does not count: the source it cites was not found\./)).toBeVisible();
  });

  it('a checklist by its name', () => {
    const checklists: Checklist[] = [
      { name: 'Season start', items: [{ id: '1', text: 'Hail nets checked' }] },
    ];
    show({ loaded: reading(SESSIONS), checklists });
    expect(
      within(card('Hail nets checked')).getByText(/On the checklist “Season start”\./),
    ).toBeVisible();
  });

  it('a sparse project: no theme, and nothing it was not asked for', () => {
    show({ loaded: reading({ A: [RUSTED] }) });
    expect(
      screen.getByText(
        'No topic is on 3 separate days with a source of its own on each. The lines are from 1 day.',
      ),
    ).toBeVisible();
    expect(screen.getByText(/There is no goal and no open question/)).toBeVisible();
    expect(screen.queryAllByRole('article')).toEqual([]);
  });

  it('an incomplete vault: it says so, and calls nothing missing', () => {
    const gaps: Gap[] = [{ kind: 'unread', count: 4, watched: 0 }];
    show({ loaded: reading({ Plans: [GOAL, QUESTION, RUSTED] }, gaps) });
    expect(screen.getByText(/Not every note was read to its end/)).toBeVisible();
    expect(screen.queryByRole('list', { name: 'Missing material' })).toBeNull();
    expect(
      within(screen.getByRole('list', { name: 'Cannot tell yet' })).getByText(
        /No line that was read is about it\./,
      ),
    ).toBeVisible();
    expect(
      within(screen.getByRole('list', { name: 'Too few sources' })).getByText(
        /there may be more\./,
      ),
    ).toBeVisible();
  });

  it('the first six cards of a long list, then all', async () => {
    const user = userEvent.setup();
    const asks = 'ash bean corn dill elder fig gourd hazel'
      .split(' ')
      .map((word) => `[question] Plant ${word} seedlings? #stated (by:noor 2026-03-01)`);
    show({ loaded: reading({ A: asks }) });
    const list = screen.getByRole('list', { name: 'Missing material' });
    expect(within(list).getAllByRole('article')).toHaveLength(6);
    await user.click(screen.getByRole('button', { name: 'Show 2 more' }));
    expect(within(list).getAllByRole('article')).toHaveLength(8);
    expect(screen.getByRole('button', { name: 'Show fewer' })).toHaveFocus();
  });
});

describe('the controls, by keyboard', () => {
  it('dismisses a theme, takes the focus to Undo, and offers it again later', async () => {
    const user = userEvent.setup();
    show();
    screen.getByRole('button', { name: 'Dismiss frost' }).focus();
    await user.keyboard('{Enter}');
    expect(screen.queryByRole('article', { name: 'frost' })).toBeNull();
    expect(screen.getByRole('status')).toHaveTextContent(
      'Dismissed “frost” until a later day brings something new about it.',
    );
    expect(screen.getByText('You dismissed every topic found.')).toBeVisible();
    expect(screen.getByRole('button', { name: 'Undo' })).toHaveFocus();
    await user.keyboard('{Enter}');
    expect(card('frost')).toBeVisible();
    expect(screen.getByRole('heading', { name: 'Themes and gaps' })).toHaveFocus();

    await user.click(screen.getByRole('button', { name: 'Dismiss frost' }));
    await user.click(screen.getByText('Dismissed and excluded'));
    await user.click(screen.getByRole('button', { name: 'Show again. Dismissed topic: frost' }));
    expect(card('frost')).toBeVisible();
    expect(screen.queryByText('Dismissed and excluded')).toBeNull();
    expect(screen.getByRole('heading', { name: 'Themes and gaps' })).toHaveFocus();
  });

  it('excludes a topic everywhere on the panel, also after a reload, for this person only', async () => {
    const user = userEvent.setup();
    const view = show();
    await user.click(screen.getByRole('button', { name: 'Exclude this topic: frost' }));
    expect(screen.queryByText(/frost damage|heaters/i)).toBeNull();
    expect(screen.getByRole('button', { name: 'Undo' })).toHaveFocus();
    view.unmount();

    const again = show();
    expect(screen.queryByRole('article', { name: 'frost' })).toBeNull();
    expect(screen.getByText('Excluded topic: frost')).toBeInTheDocument();
    again.unmount();

    show({ viewer: { ...VIEWER, actor: 'person:noor' } });
    expect(card('frost')).toBeVisible();
  });

  it('says that an item is left out by an excluded topic, not that nothing was asked', async () => {
    const user = userEvent.setup();
    const checklists = [{ name: 'Season', items: [{ id: '1', text: 'Frost protection' }] }];
    show({ loaded: reading(SESSIONS), checklists });
    await user.click(screen.getByRole('button', { name: 'Exclude this topic: frost' }));
    expect(screen.getByText(/1 goal, question or item left out/)).toBeVisible();
    expect(screen.queryByText(/no checklist was given/)).toBeNull();
  });

  it('keeps the focus on the panel when another tab takes the focused card away', () => {
    show();
    screen.getByRole('button', { name: 'Dismiss frost' }).focus();
    act(() => {
      updateChoices(VIEWER.actor, VAULT, (c) => excludeTopic(c, { key: 'frost', label: 'frost' }));
    });
    expect(screen.queryByRole('article', { name: 'frost' })).toBeNull();
    expect(screen.getByRole('heading', { name: 'Themes and gaps' })).toHaveFocus();
  });

  it('drops the notice, and its Undo, when another tab takes the choice back', async () => {
    const user = userEvent.setup();
    show();
    await user.click(screen.getByRole('button', { name: 'Exclude this topic: frost' }));
    act(() => {
      updateChoices(VIEWER.actor, VAULT, (c) => includeTopic(c, 'frost'));
    });
    expect(card('frost')).toBeVisible();
    expect(screen.getByRole('status')).toBeEmptyDOMElement();
    expect(screen.queryByRole('button', { name: 'Undo' })).toBeNull();
    expect(screen.getByRole('heading', { name: 'Themes and gaps' })).toHaveFocus();
  });

  it('drops the notice when a new reading brings the theme back', async () => {
    const user = userEvent.setup();
    const view = show();
    await user.click(screen.getByRole('button', { name: 'Dismiss frost' }));
    // Read again with nothing new: it stays dismissed, and the notice stays true.
    view.rerender(panel({ loaded: reading({ ...SESSIONS, Other: ['[fact] Rain #stated'] }) }));
    expect(screen.queryByRole('article', { name: 'frost' })).toBeNull();
    expect(screen.getByRole('button', { name: 'Undo' })).toHaveFocus();
    const later = '[idea] Frost candles #stated (by:scout 2026-03-09) src:[[Session 2026-02-02]]';
    view.rerender(panel({ loaded: reading({ ...SESSIONS, Later: [later] }) }));
    expect(card('frost')).toBeVisible();
    expect(screen.getByRole('status')).toBeEmptyDOMElement();
    expect(screen.queryByRole('button', { name: 'Undo' })).toBeNull();
    expect(screen.getByRole('heading', { name: 'Themes and gaps' })).toHaveFocus();
  });

  it('drops the notice when a new reading changes a gap, also one copied since', async () => {
    const user = userEvent.setup();
    const view = show({ loaded: reading({ Pumps: [QUESTION] }) });
    const name = 'Which pump survives salty water?';
    await user.click(screen.getByRole('button', { name: `Dismiss the gap: ${name}` }));
    expect(screen.getByRole('status')).not.toBeEmptyDOMElement();
    const test = '[fact] Bronze pump survives salty water #stated (by:scout 2026-03-02) src:[[T]]';
    view.rerender(panel({ loaded: reading({ A: [QUESTION], Pumps: [QUESTION, test] }) }));
    expect(card(name)).toBeVisible();
    expect(screen.getByRole('status')).toBeEmptyDOMElement();
    expect(screen.queryByRole('button', { name: 'Undo' })).toBeNull();
  });

  it('leaves the focus to a control that took it as the card went', () => {
    const page = (asks: boolean, loaded = reading(SESSIONS)) => (
      <>
        {asks ? <Field /> : null}
        {panel({ loaded })}
      </>
    );
    const view = render(page(false));
    screen.getByRole('button', { name: 'Dismiss frost' }).focus();
    view.rerender(page(true, reading({})));
    expect(screen.getByRole('textbox', { name: 'Name' })).toHaveFocus();
  });

  it('takes no focus that was not on the panel', () => {
    show();
    act(() => {
      updateChoices(VIEWER.actor, VAULT, (c) => excludeTopic(c, { key: 'frost', label: 'frost' }));
    });
    expect(document.body).toHaveFocus();
  });

  it('dismisses one gap and leaves the other', async () => {
    const user = userEvent.setup();
    show();
    await user.click(
      screen.getByRole('button', { name: 'Dismiss the gap: Harvest without hired pickers' }),
    );
    expect(screen.queryByRole('list', { name: 'Missing material' })).toBeNull();
    expect(card('Which pump survives salty water?')).toBeVisible();
    await user.keyboard('{Enter}');
    expect(card('Harvest without hired pickers')).toBeVisible();
  });
});

describe('who may see it', () => {
  it('shows nothing of a reading once its vault is not one the viewer can read', () => {
    const view = show();
    screen.getByRole('button', { name: 'Dismiss frost' }).focus();
    view.rerender(panel({ viewer: { actor: VIEWER.actor, readable: [] } }));
    expect(screen.getByRole('alert')).toHaveFocus();
    expect(screen.getByRole('alert')).toHaveTextContent('That is not in a vault you can read.');
    expect(document.body.textContent).toBe('That is not in a vault you can read.');
  });

  it('carries no notice over to another person or project', async () => {
    const user = userEvent.setup();
    const view = show();
    await user.click(screen.getByRole('button', { name: 'Dismiss frost' }));
    view.rerender(panel({ viewer: { ...VIEWER, actor: 'person:noor' } }));
    expect(screen.getByRole('status')).toBeEmptyDOMElement();
    expect(card('frost')).toBeVisible();
  });

  it('asks no server for anything', () => {
    const fetch = vi.spyOn(globalThis, 'fetch');
    show();
    expect(fetch).not.toHaveBeenCalled();
  });
});
