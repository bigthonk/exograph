// The palette's live actions (design spec 5: "Toggle live firing", "Open trace drawer"),
// offered once M4's routes are served, like the toggle and the drawer themselves.

import { LiveIcon } from '../atlas/icons';
import { atlasSearch, readAtlasLocation } from '../atlas/url';
import type { Command } from '../command/types';
import { TraceIcon } from '../components/icons';
import { requestTraceDrawer } from './drawer-request';
import { liveBackendServed } from './source';

/**
 * The address that turns live firing over: on the atlas, its own address with `live`
 * flipped (a history entry, so Back turns it back, spec 2); elsewhere, the atlas with
 * live firing on.
 */
export function liveFiringToggled(at: { pathname: string; search: string }): string {
  const onAtlas = at.pathname === '/atlas' || at.pathname.startsWith('/atlas/');
  if (!onAtlas) return '/atlas?live=1';
  const here = readAtlasLocation(new URLSearchParams(at.search));
  return `/atlas${atlasSearch({ ...here, live: !here.live })}`;
}

export function liveCommands(served = liveBackendServed()): readonly Command[] {
  if (!served) return [];
  return [
    {
      id: 'live.firing',
      title: 'Toggle live firing',
      group: 'Actions',
      subtitle: 'Light the notes agents touch on the atlas',
      keywords: ['live', 'firing', 'pulse', 'agents', 'atlas'],
      icon: LiveIcon,
      run: ({ navigate, location }) => {
        navigate(liveFiringToggled(location));
      },
    },
    {
      id: 'live.trace',
      title: 'Open trace drawer',
      group: 'Actions',
      subtitle: 'Agent calls as they happen',
      keywords: ['trace', 'live', 'agents', 'calls', 'steps', 'replay'],
      icon: TraceIcon,
      run: () => {
        requestTraceDrawer();
      },
    },
  ];
}
