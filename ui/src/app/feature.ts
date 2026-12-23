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
  /** The second key of its `g` chord: `g` then `a` opens the Atlas (design spec, section 6). */
  chord: string;
  icon: ComponentType<IconProps>;
  /** A count beside its entry in the sidebar and tab bar; it renders nothing at zero. */
  badge?: ComponentType;
  /**
   * For a view that shows the shared selection (selection.ts) and keeps it in its
   * address: whether these parameters of its address choose something, or choose nothing
   * on purpose, as the Atlas's overview does. False leaves what was selected as it was,
   * but for the day, which always follows the address.
   * The frame's links hand the selection to every view that has this.
   */
  selects?: (params: URLSearchParams) => boolean;
  /** Loaded when first visited, so the first page stays small. */
  page: LazyExoticComponent<ComponentType>;
  /** Commands the palette always lists. */
  commands?: readonly Command[];
  /** Commands for what was typed into the palette, such as "Search for …". */
  commandsFor?: (query: string) => Command[];
  /** The keys the view binds (with useCharacterKeys), listed in the keyboard map. */
  keys?: readonly KeyHint[];
}

/** One row of the keyboard map: keys pressed one after another, and what they do. */
export interface KeyHint {
  keys: readonly string[];
  action: string;
}
