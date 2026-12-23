// The entry of the benchmark's own page (index.html beside this file): the progressive
// prototype, or with `?profile=<vault>` the read-only rendering profile. The app's entry
// (src/main.tsx) does not load it.
//
//   /?vault=<id>             the prototype, with that vault focused
//   /?vault=<id>&poll=0      the same, never looking for changes by itself
//   /?profile=<id>           the rendering profile of that vault

import '../../../styles.css';

import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';

import { createClient } from '../../../api/client';
import { captureTokenFromLocation, readToken } from '../../../api/token';
import { applyStoredPreferences } from '../../../theme/initial';
import { PerfPage } from './PerfPage';

captureTokenFromLocation();
applyStoredPreferences();

const root = document.getElementById('root');
if (!root) throw new Error('index.html has no #root');

createRoot(root).render(
  <StrictMode>
    <PerfPage api={createClient({ getToken: readToken })} />
  </StrictMode>,
);
