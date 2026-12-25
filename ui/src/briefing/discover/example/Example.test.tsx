// discover-1 of eval/discover.md: "I wrote down when the last winter sailing leaves. Is there
// something older that bears on it?" The briefing as it is cannot say (the first test); the
// panel can (the second).

import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import { SessionContext } from '../../../app/session-context';
import { KeyboardContext } from '../../../keyboard/context';
import { ThemeProvider } from '../../../theme/theme';
import BriefingPage from '../../BriefingPage';
import { resetMemory } from '../../memory';
import { resetRediscovery } from '../../rediscovery/state';
import { TERN, TODAY, WORDS, ternClient } from '../testing';
import { Example } from './Example';

beforeEach(() => {
  resetMemory();
  resetRediscovery();
  vi.useFakeTimers({ toFake: ['Date'], now: new Date(`${TODAY}T09:00:00`) });
});
afterEach(() => {
  vi.useRealTimers();
});

it('the briefing alone lists the new line and nothing older that bears on it', async () => {
  render(
    <SessionContext.Provider
      value={{
        state: { status: 'ready', session: TERN.session },
        api: ternClient(),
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
        <MemoryRouter initialEntries={['/briefing?vault=team%2Ftern&since=2026-12-01']}>
          <BriefingPage />
        </MemoryRouter>
      </KeyboardContext.Provider>
    </SessionContext.Provider>,
  );
  await screen.findByText(WORDS.sailing);
  expect(document.body).not.toHaveTextContent(WORDS.lowWater);
});

it('the panel has the older line, why now, and the source they share', async () => {
  render(
    <ThemeProvider>
      <MemoryRouter>
        <Example />
      </MemoryRouter>
    </ThemeProvider>,
  );
  expect(await screen.findByText(WORDS.lowWater)).toBeVisible();
  expect(screen.getByText('644 days apart')).toBeVisible();
  expect(screen.getByRole('link', { name: 'Tide survey' })).toBeVisible();
});
