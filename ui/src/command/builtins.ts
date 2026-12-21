import { KeyboardIcon, MonitorIcon, MoonIcon, SunIcon } from '../components/icons';
import type { Command } from './types';

/** Commands that belong to no view, in the palette's order: Actions, then Theme. */
export const BUILTIN_COMMANDS: readonly Command[] = [
  {
    id: 'help.keys',
    title: 'Keyboard map',
    group: 'Actions',
    keywords: ['shortcuts', 'keys', 'help', 'motion'],
    icon: KeyboardIcon,
    run: ({ openKeyboardMap }) => {
      openKeyboardMap();
    },
  },
  {
    id: 'theme.light',
    title: 'Light theme',
    group: 'Theme',
    keywords: ['appearance', 'colour', 'color'],
    icon: SunIcon,
    run: ({ setTheme }) => {
      setTheme('light');
    },
  },
  {
    id: 'theme.dark',
    title: 'Dark theme',
    group: 'Theme',
    keywords: ['appearance', 'colour', 'color', 'night'],
    icon: MoonIcon,
    run: ({ setTheme }) => {
      setTheme('dark');
    },
  },
  {
    id: 'theme.system',
    title: 'System theme',
    group: 'Theme',
    keywords: ['appearance', 'auto', 'follow'],
    icon: MonitorIcon,
    run: ({ setTheme }) => {
      setTheme('system');
    },
  },
];
