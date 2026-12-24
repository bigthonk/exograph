import { lazy } from 'react';

import type { Feature } from '../app/feature';
import { AtlasIcon } from '../components/icons';
import { liveBackendServed } from '../live/source';

// The live firing overlay (M4) paints on the atlas through this hook (design spec 8.6).
export { useAtlasFiring } from './firing';
export type { AtlasFiring, AtlasPulse, FiringPlace, PulseKind } from './firing';

export const atlas: Feature = {
  id: 'atlas',
  title: 'Atlas',
  summary:
    'Vaults as islands, the notes and typed edges in them, and the code of every indexed repository.',
  path: '/atlas',
  chord: 'a',
  icon: AtlasIcon,
  selects: () => true,
  page: lazy(() => import('./AtlasPage')),
  commands: [
    {
      id: 'atlas.open',
      title: 'Atlas',
      group: 'Go to',
      keywords: ['graph', 'map', 'brain', 'repositories', 'code'],
      icon: AtlasIcon,
      run: ({ navigate }) => {
        navigate('/atlas');
      },
    },
  ],
  keys: [
    { keys: ['↑', '↓', 'Home', 'End'], action: 'Atlas: move in the vault tree' },
    { keys: ['→', '←'], action: 'Atlas: open or close a vault or folder' },
    { keys: ['Shift', '←↑→↓'], action: 'Atlas: pan the map' },
    { keys: ['+', '−'], action: 'Atlas: zoom in or out' },
    { keys: ['0'], action: 'Atlas: fit every readable vault' },
    { keys: ['f'], action: "Atlas: focus the selected note's neighbourhood" },
    { keys: ['[', ']'], action: 'Atlas: previous or next note in the folder' },
    { keys: ['Enter'], action: 'Atlas: open the selected note in the Inspector' },
    { keys: ['Esc'], action: 'Atlas: clear the selection, then leave the neighbourhood' },
    { keys: ['↑', '↓', '←', '→'], action: 'Atlas code: move among the tiles' },
    { keys: ['Esc'], action: 'Atlas code: go up a level, then back to the map' },
    // Until M4's routes are served, Live is hidden (spec 8.6), and so are its keys.
    ...(liveBackendServed()
      ? [
          { keys: ['l'], action: 'Atlas: turn live firing on or off' },
          { keys: ['t'], action: 'Atlas: open or close the trace drawer' },
        ]
      : []),
    { keys: ['←', '→'], action: 'Scrubber: step one tick' },
    { keys: ['Home', 'End'], action: 'Scrubber: oldest tick, or now' },
  ],
};
