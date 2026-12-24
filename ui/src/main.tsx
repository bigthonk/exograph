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
applyStoredPreferences();

const root = document.getElementById('root');
if (!root) throw new Error('index.html has no #root');

const app = createRoot(root);
function render() {
  app.render(
    <StrictMode>
      <ThemeProvider>
        <SessionProvider>
          <RouterProvider router={makeRouter()} />
        </SessionProvider>
      </ThemeProvider>
    </StrictMode>,
  );
}

// If the browser disallows the channel, the regular sign-in page still works.
void receiveLocalToken().then(render, render);
