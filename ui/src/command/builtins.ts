import { MonitorIcon, MoonIcon, SunIcon } from '../components/icons';
import type { Command } from './types';

/** Commands that belong to no view. */
export const BUILTIN_COMMANDS: readonly Command[] = [
  {
    id: 'theme.light',
    title: 'Use the light theme',
    group: 'Theme',
    keywords: ['appearance', 'colour', 'color'],
    icon: SunIcon,
    run: ({ setTheme }) => {
      setTheme('light');
    },
  },
  {
    id: 'theme.dark',
    title: 'Use the dark theme',
    group: 'Theme',
    keywords: ['appearance', 'colour', 'color', 'night'],
    icon: MoonIcon,
    run: ({ setTheme }) => {
      setTheme('dark');
    },
  },
  {
    id: 'theme.system',
    title: 'Follow the system theme',
    group: 'Theme',
    keywords: ['appearance', 'auto'],
    icon: MonitorIcon,
    run: ({ setTheme }) => {
      setTheme('system');
    },
  },
];
