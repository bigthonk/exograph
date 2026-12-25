// The entry of the demo's own page (index.html beside this file). The app's entry
// (src/main.tsx) does not load it, and it makes no request once it is open.

import '../../../styles.css';

import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';

import { applyStoredPreferences } from '../../../theme/initial';
import { fictionalProject } from '../fixture';
import { MovieDemo } from './MovieDemo';

applyStoredPreferences();

const root = document.getElementById('root');
if (!root) throw new Error('index.html has no #root');

createRoot(root).render(
  <StrictMode>
    <MovieDemo input={fictionalProject()} />
  </StrictMode>,
);
