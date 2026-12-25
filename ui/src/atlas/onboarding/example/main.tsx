// The entry of the example's own page. The app does not load it, and it calls no server.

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
