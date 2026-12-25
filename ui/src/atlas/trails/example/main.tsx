// The entry of the example page (index.html beside this file), for `npm run dev`. The app
// does not load it, and the build leaves it out.

import '../../../styles.css';

import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { MemoryRouter } from 'react-router';

import { applyStoredPreferences } from '../../../theme/initial';
import { ThemeProvider } from '../../../theme/theme';
import { Example } from './Example';

applyStoredPreferences();

const root = document.getElementById('root');
if (!root) throw new Error('index.html has no #root');

createRoot(root).render(
  <StrictMode>
    <ThemeProvider>
      <MemoryRouter>
        <Example />
      </MemoryRouter>
    </ThemeProvider>
  </StrictMode>,
);
