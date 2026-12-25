// The question this card answers, as an evaluation would ask it: "I open the briefing on a
// day on which nobody wrote anything. Is there something of the past worth my time, and
// why today?" The briefing as it is cannot say (the first test); the card can (the second).

import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { SessionContext } from '../../../app/session-context';
import { KeyboardContext } from '../../../keyboard/context';
import BriefingPage from '../../BriefingPage';
import { resetMemory } from '../../memory';
import { resetRediscovery } from '../state';
import { LANTERN, TODAY, lanternClient } from '../testing';
import { Example } from './Example';

const LOANS = 'Loans run for 21 days, with one renewal';

beforeEach(() => {
  resetMemory();
  resetRediscovery();
  vi.useFakeTimers({ toFake: ['Date'], now: new Date(`${TODAY}T09:00:00`) });
});
afterEach(() => {
  vi.useRealTimers();
});

describe('a day on which nobody wrote anything', () => {
  it('has nothing to say in the briefing alone', async () => {
    render(
      <SessionContext.Provider
        value={{
          state: { status: 'ready', session: LANTERN.session },
          api: lanternClient(),
          signIn: () => undefined,
          signOut: () => undefined,
          retry: () => undefined,
        }}
      >
        <KeyboardContext.Provider
          value={{
            characterKeys: true,
            setCharacterKeys: () => undefined,
            overlayOpen: false,
            openKeyboardMap: () => undefined,
          }}
        >
          <MemoryRouter initialEntries={['/briefing?vault=team%2Flantern']}>
            <BriefingPage />
          </MemoryRouter>
        </KeyboardContext.Provider>
      </SessionContext.Provider>,
    );
    await screen.findByRole('heading', { name: /^Changes 0$/ });
    expect(document.body).not.toHaveTextContent(LOANS);
    expect(screen.queryAllByRole('article')).toEqual([]);
  });

  it('has one memory on the card, with the reason and the source', async () => {
    render(
      <MemoryRouter>
        <Example />
      </MemoryRouter>,
    );
    await screen.findByRole('heading', { name: LOANS, level: 3 });
    expect(screen.getByText('It was said or observed on this day, one year ago.')).toBeVisible();
    expect(screen.getByRole('link', { name: 'Lantern meeting 2025-12-10' })).toBeVisible();
  });
});
