// The example's own page, for `npm run dev`:
//
//   http://localhost:5173/src/briefing/discover/example/
//   http://localhost:5173/src/briefing/discover/example/?cutoff=2026-12-07
//   http://localhost:5173/src/briefing/discover/example/?quiet
//   http://localhost:5173/src/briefing/discover/example/?exclude=quays
//
// `cutoff` is the day of a view of an earlier day, `quiet` finds no connection, `exclude`
// leaves out a folder. The page takes the day of the fixture's story for today. The app does
// not load this file.

import '../../../styles.css';

import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { MemoryRouter } from 'react-router';

import { applyStoredPreferences } from '../../../theme/initial';
import { ThemeProvider } from '../../../theme/theme';
import { TODAY } from '../testing';
import { Example } from './Example';

const noon = new Date(`${TODAY}T12:00:00`).getTime();
const systemDate = Date;
const ahead = noon - systemDate.now();
globalThis.Date = new Proxy(systemDate, {
  construct: (target, args: [] | [number]) =>
    args.length === 0 ? new target(target.now() + ahead) : new target(...args),
});

applyStoredPreferences();

const root = document.getElementById('root');
if (!root) throw new Error('index.html has no #root');
const asked = new URLSearchParams(window.location.search);

createRoot(root).render(
  <StrictMode>
    <ThemeProvider>
      <MemoryRouter>
        <Example
          cutoff={asked.get('cutoff') ?? undefined}
          quiet={asked.has('quiet')}
          exclude={asked.get('exclude') ?? undefined}
        />
      </MemoryRouter>
    </ThemeProvider>
  </StrictMode>,
);
