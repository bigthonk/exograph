// The signed-in frame: the sidebar of views, the top bar, the command palette, and the
// current view.

import { Suspense, useCallback, useMemo, useState } from 'react';
import { NavLink, Outlet, useNavigate } from 'react-router';

import { BUILTIN_COMMANDS } from '../command/builtins';
import { CommandPalette } from '../command/CommandPalette';
import type { Command, CommandContext } from '../command/types';
import { useCommandHotkey } from '../command/useHotkey';
import { Kbd } from '../components/Kbd';
import { modKeyLabel } from '../components/keys';
import {
  LogoMark,
  LogOutIcon,
  MonitorIcon,
  MoonIcon,
  SearchIcon,
  SunIcon,
} from '../components/icons';
import { LoadingState } from '../components/states';
import { useTheme } from '../theme/theme-context';
import type { ThemePreference } from '../theme/theme-context';
import { FEATURES } from './features';
import { useReadySession, useSession } from './session-context';

/** The views, below the top bar on narrow screens, where the sidebar is hidden. */
function TabBar() {
  return (
    <nav
      aria-label="Views"
      className="flex shrink-0 gap-1 overflow-x-auto border-b border-line bg-surface px-2 py-1.5 md:hidden"
    >
      {FEATURES.map((feature) => {
        const Icon = feature.icon;
        return (
          <NavLink
            key={feature.id}
            to={feature.path}
            className={({ isActive }) =>
              `flex shrink-0 items-center gap-1.5 rounded-md px-2.5 py-1.5 text-xs font-medium ${
                isActive ? 'bg-accent-soft text-accent-soft-fg' : 'text-fg-muted hover:text-fg'
              }`
            }
          >
            <Icon size={15} />
            {feature.title}
          </NavLink>
        );
      })}
    </nav>
  );
}

function Sidebar() {
  return (
    <nav aria-label="Views" className="flex flex-col gap-0.5 p-3">
      {FEATURES.map((feature) => {
        const Icon = feature.icon;
        return (
          <NavLink
            key={feature.id}
            to={feature.path}
            title={feature.summary}
            className={({ isActive }) =>
              `group flex items-center gap-3 rounded-lg px-3 py-2 text-sm font-medium transition-colors duration-(--duration-fast) ${
                isActive
                  ? 'bg-accent-soft text-accent-soft-fg'
                  : 'text-fg-muted hover:bg-surface-2 hover:text-fg'
              }`
            }
          >
            <Icon />
            <span>{feature.title}</span>
          </NavLink>
        );
      })}
    </nav>
  );
}

const THEMES: ReadonlyArray<{ value: ThemePreference; label: string; Icon: typeof SunIcon }> = [
  { value: 'light', label: 'Light', Icon: SunIcon },
  { value: 'dark', label: 'Dark', Icon: MoonIcon },
  { value: 'system', label: 'System', Icon: MonitorIcon },
];

function ThemeSwitch() {
  const { preference, setPreference } = useTheme();
  return (
    <div
      role="radiogroup"
      aria-label="Theme"
      className="flex rounded-lg border border-line bg-surface-2 p-0.5"
    >
      {THEMES.map(({ value, label, Icon }) => (
        <button
          key={value}
          type="button"
          role="radio"
          aria-checked={preference === value}
          aria-label={`${label} theme`}
          title={`${label} theme`}
          onClick={() => {
            setPreference(value);
          }}
          className={`grid size-7 place-items-center rounded-md transition-colors duration-(--duration-fast) ${
            preference === value ? 'bg-surface text-fg shadow-sm' : 'text-fg-subtle hover:text-fg'
          }`}
        >
          <Icon size={15} />
          <span className="sr-only">{label}</span>
        </button>
      ))}
    </div>
  );
}

function Identity() {
  const session = useReadySession();
  const { signOut } = useSession();
  const name = session.caller.actor.replace(/^(person|agent):/, '');
  return (
    <div className="flex items-center gap-2">
      {/* Hidden from sight on narrow screens, never from assistive technology. */}
      <div className="sr-only text-right sm:not-sr-only">
        <p className="text-sm leading-tight font-medium text-fg" title={session.caller.actor}>
          {name}
        </p>
        <p className="text-[11px] leading-tight text-fg-subtle">
          {session.mode === 'local' ? 'local' : 'hosted'} · {session.vaults.read.length} vaults
        </p>
      </div>
      <div
        aria-hidden="true"
        className="grid size-8 place-items-center rounded-full bg-accent-soft text-sm font-semibold text-accent-soft-fg uppercase"
      >
        {name.charAt(0)}
      </div>
      {session.mode === 'hosted' ? (
        <button
          type="button"
          onClick={signOut}
          title="Sign out of this tab"
          className="grid size-8 place-items-center rounded-lg text-fg-subtle hover:bg-surface-2 hover:text-fg"
        >
          <LogOutIcon size={16} />
          <span className="sr-only">Sign out</span>
        </button>
      ) : null}
    </div>
  );
}

export function Shell() {
  const navigate = useNavigate();
  const { setPreference } = useTheme();
  const [paletteOpen, setPaletteOpen] = useState(false);
  const togglePalette = useCallback(() => {
    setPaletteOpen((open) => !open);
  }, []);
  useCommandHotkey(togglePalette);

  const commands = useMemo<Command[]>(
    () => [...FEATURES.flatMap((f) => f.commands ?? []), ...BUILTIN_COMMANDS],
    [],
  );
  const commandsFor = useCallback(
    (query: string) => FEATURES.flatMap((f) => f.commandsFor?.(query) ?? []),
    [],
  );
  const context = useMemo<CommandContext>(
    () => ({
      navigate: (to) => {
        void navigate(to);
      },
      setTheme: setPreference,
    }),
    [navigate, setPreference],
  );

  return (
    <div className="flex h-full">
      {/* While the palette is open, the page behind it can be neither reached nor read. */}
      <div className="flex min-w-0 flex-1" inert={paletteOpen}>
        <a
          href="#main"
          className="sr-only z-50 rounded-md bg-surface px-3 py-2 text-sm focus:not-sr-only focus:fixed focus:top-2 focus:left-2"
        >
          Skip to content
        </a>
        <aside className="hidden w-60 shrink-0 flex-col border-r border-line bg-surface md:flex">
          <div className="flex h-14 items-center gap-2.5 border-b border-line px-5">
            <LogoMark size={22} className="text-accent" />
            <span className="text-[15px] font-semibold tracking-tight">Exograph</span>
          </div>
          <Sidebar />
          <div className="mt-auto border-t border-line p-4 text-[11px] leading-relaxed text-fg-subtle">
            Every line here carries who wrote it, for whom, and on what evidence.
          </div>
        </aside>
        <div className="flex min-w-0 flex-1 flex-col">
          <header className="flex h-14 shrink-0 items-center gap-3 border-b border-line bg-surface/80 px-4 backdrop-blur lg:px-6">
            <button
              type="button"
              onClick={togglePalette}
              aria-haspopup="dialog"
              aria-keyshortcuts="Meta+K Control+K"
              className="flex h-9 w-full max-w-md items-center gap-2.5 rounded-lg border border-line bg-surface-2 px-3 text-sm text-fg-subtle transition-colors duration-(--duration-fast) hover:border-line-strong hover:text-fg-muted"
            >
              <SearchIcon size={16} />
              <span className="flex-1 text-left">Search or jump to…</span>
              <span className="hidden items-center gap-1 sm:flex">
                <Kbd>{modKeyLabel()}</Kbd>
                <Kbd>K</Kbd>
              </span>
            </button>
            <div className="ml-auto flex items-center gap-3">
              <div className="hidden sm:block">
                <ThemeSwitch />
              </div>
              <Identity />
            </div>
          </header>
          <TabBar />
          <main id="main" tabIndex={-1} className="min-h-0 flex-1 overflow-y-auto outline-none">
            <Suspense
              fallback={
                <div className="mx-auto max-w-5xl px-10 py-10">
                  <LoadingState label="Loading the view" />
                </div>
              }
            >
              <Outlet />
            </Suspense>
          </main>
        </div>
      </div>
      <CommandPalette
        open={paletteOpen}
        onClose={() => {
          setPaletteOpen(false);
        }}
        commands={commands}
        commandsFor={commandsFor}
        context={context}
      />
    </div>
  );
}
