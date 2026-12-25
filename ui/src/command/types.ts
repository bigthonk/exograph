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
  /** Keep the mark outside the truncated note title and snippet. */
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
  /** When true, the row wraps, with its subtitle on a line of its own, instead of being
   * cut off: for text that must be read whole, such as the search error row. */
  wrap?: boolean;
}
