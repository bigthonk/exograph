import type { ComponentType } from 'react';

import type { IconProps } from '../components/icons';
import type { ThemePreference } from '../theme/theme-context';

/** What a command may do when it runs. */
export interface CommandContext {
  navigate: (to: string) => void;
  /** Where the person is when the command runs. */
  location: { pathname: string; search: string };
  setTheme: (preference: ThemePreference) => void;
  openKeyboardMap: () => void;
}

/** One entry of the command palette (Cmd+K). */
export interface Command {
  /** Unique across the palette, such as `atlas.open`. */
  id: string;
  title: string;
  /** The heading it is listed under: Go to, Search, Actions, Theme, ... */
  group: string;
  subtitle?: string;
  /** Verified citation text, kept separate from the address and the action. */
  preview?: string;
  /** A note hit that was replaced: the mark stands before its subtitle. */
  superseded?: boolean;
  /** Other words it is found by. */
  keywords?: readonly string[];
  icon?: ComponentType<IconProps>;
  run: (context: CommandContext) => void;
  /** When true, running the row leaves the palette open (the search error row). */
  stayOpen?: boolean;
  /** When true, the row is listed but does nothing (marked aria-disabled), as the search
   * error row while the server's wait runs or when a retry cannot help. */
  disabled?: boolean;
  /** The row wraps, with its subtitle on a line of its own, instead of being cut off at one
   * line. `whole` is for text that must be read whole, such as the search error row or a note
   * hit that starts like another; `short` stops after a few lines, as a note hit may be long. */
  wrap?: 'whole' | 'short';
}
