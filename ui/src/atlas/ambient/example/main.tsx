// The example page: the real map engine on 1,200 invented notes, with the idle layer over
// it as an integration mounts it. It talks to no server. README.md says how to open it.
//
//   /                 the map; switch the motion on, then leave it alone for 4 seconds
//   /?at=4500         the same map 4.5 s into a breath: one still picture, the same every time
//   /?vaults=3        three vaults as islands, instead of one by its folders
//   /?zoom=0.8        the map at that zoom, instead of fitted

import '../../../styles.css';

import { createRoot } from 'react-dom/client';

import { applyStoredPreferences } from '../../../theme/initial';
import { ThemeProvider } from '../../../theme/theme';
import { Example } from './Example';

applyStoredPreferences();
const root = document.getElementById('root');
if (!root) throw new Error('index.html has no #root');
createRoot(root).render(
  <ThemeProvider>
    <Example />
  </ThemeProvider>,
);
