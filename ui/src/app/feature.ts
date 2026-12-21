import type { ComponentType, LazyExoticComponent } from 'react';

import type { Command } from '../command/types';
import type { IconProps } from '../components/icons';

/**
 * One view of the UI. Each lives in its own folder (src/atlas, src/search, ...) and
 * describes itself in that folder's index.ts; the router, the sidebar and the command
 * palette are built from the list in features.ts. A feature changes only its own
 * folder.
 */
export interface Feature {
  id: string;
  title: string;
  /** One line: what the view is for. */
  summary: string;
  /** Its route, such as `/atlas`; everything below it belongs to the view too. */
  path: string;
  icon: ComponentType<IconProps>;
  /** Loaded when first visited, so the first page stays small. */
  page: LazyExoticComponent<ComponentType>;
  /** Commands the palette always lists. */
  commands?: readonly Command[];
  /** Commands for what was typed into the palette, such as "Search for …". */
  commandsFor?: (query: string) => Command[];
}
