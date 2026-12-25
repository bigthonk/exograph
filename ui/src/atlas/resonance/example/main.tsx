// The example on its own page of the dev server (README.md). No view links to it, and the
// build leaves it out.
import { createRoot } from 'react-dom/client';
import { MemoryRouter } from 'react-router';

import '../../../styles.css';
import { ThemeProvider } from '../../../theme/theme';
import { Example } from './Example';

const root = document.getElementById('root');
if (root) {
  createRoot(root).render(
    <ThemeProvider>
      <MemoryRouter>
        <Example />
      </MemoryRouter>
    </ThemeProvider>,
  );
}
