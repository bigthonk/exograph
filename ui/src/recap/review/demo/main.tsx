// The entry of the demo's own page (index.html beside this file). The app does not load it.

import '../../../styles.css';

import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { MemoryRouter } from 'react-router';

import { applyStoredPreferences } from '../../../theme/initial';
import { ThemeProvider } from '../../../theme/theme';
import { Demo } from './Demo';

applyStoredPreferences();

const root = document.getElementById('root');
if (!root) throw new Error('index.html has no #root');

createRoot(root).render(
  <StrictMode>
    <ThemeProvider>
      <MemoryRouter>
        <Demo />
      </MemoryRouter>
    </ThemeProvider>
  </StrictMode>,
);
