import './styles.css';

import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { RouterProvider } from 'react-router';

import { captureTokenFromLocation } from './api/token';
import { receiveLocalToken } from './app/local-tab';
import { makeRouter } from './app/router';
import { SessionProvider } from './app/session';
import { applyStoredPreferences } from './theme/initial';
import { ThemeProvider } from './theme/theme';

// Before anything renders: move a token from the link into this tab's storage, and out
// of the address bar.
captureTokenFromLocation();
const pendingToken = receiveLocalToken();
applyStoredPreferences();

const root = document.getElementById('root');
if (!root) throw new Error('index.html has no #root');

createRoot(root).render(
  <StrictMode>
    <ThemeProvider>
      <SessionProvider pendingToken={pendingToken}>
        <RouterProvider router={makeRouter()} />
      </SessionProvider>
    </ThemeProvider>
  </StrictMode>,
);
