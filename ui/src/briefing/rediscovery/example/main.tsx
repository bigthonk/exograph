// The example's own page, for `npm run dev`:
//
//   http://localhost:5173/src/briefing/rediscovery/example/
//   http://localhost:5173/src/briefing/rediscovery/example/?day=2027-02-28
//
// `day` is the day the page takes for today; without it, the day of the fixture's story.
// The app does not load this file.

import '../../../styles.css';

import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { MemoryRouter } from 'react-router';

import { applyStoredPreferences } from '../../../theme/initial';
import { isDay } from '../../time';
import { TODAY } from '../testing';
import { Example } from './Example';

const asked = new URLSearchParams(window.location.search).get('day') ?? '';
const noon = new Date(`${isDay(asked) ? asked : TODAY}T12:00:00`).getTime();
const systemDate = Date;
const ahead = noon - systemDate.now();
globalThis.Date = new Proxy(systemDate, {
  construct: (target, args: [] | [number]) =>
    args.length === 0 ? new target(target.now() + ahead) : new target(...args),
});

applyStoredPreferences();

const root = document.getElementById('root');
if (!root) throw new Error('index.html has no #root');

createRoot(root).render(
  <StrictMode>
    <MemoryRouter>
      <Example />
    </MemoryRouter>
  </StrictMode>,
);
