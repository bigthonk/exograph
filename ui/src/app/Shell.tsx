// The signed-in frame (design spec, section 4): the skip link, the sidebar of views (a
// tab bar below 768px), the top bar, the current view, and the overlays the frame owns:
// the command palette, the keyboard map and quick capture.

import {
  Suspense,
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from 'react';
import { NavLink, Outlet, useLocation, useNavigate } from 'react-router';

import { BUILTIN_COMMANDS } from '../command/builtins';
import { CommandPalette } from '../command/CommandPalette';
import type { Command, CommandContext } from '../command/types';
import { Button } from '../components/Button';
import { CAPTURE_COMMANDS, CaptureHost, requestCapture } from '../compose/capture';
import { onCaptureRequest } from '../compose/capture-request';
import { Kbd } from '../components/Kbd';
import { modKeyLabel } from '../components/keys';
import {
  KeyboardIcon,
  LogoMark,
  LogOutIcon,
  MonitorIcon,
  MoonIcon,
  PlusIcon,
  SearchIcon,
  SunIcon,
} from '../components/icons';
import { LoadingState } from '../components/states';
import { KeyboardContext, type KeyboardValue } from '../keyboard/context';
import { LiveHost } from '../live';
import { COMPOSE_COMMANDS } from '../inspector/commands';
import { isSinglePerson } from '../inspector/gate';
import { liveCommands } from '../live/commands';
import { KeyboardMap } from '../keyboard/KeyboardMap';
import { SEARCH_FIELD } from '../keyboard/keys';
import { useFrameKeys } from '../keyboard/useFrameKeys';
import { readStored, writeStored } from '../theme/storage';
import { useTheme } from '../theme/theme-context';
import type { ThemePreference } from '../theme/theme-context';
import { FEATURES } from './features';
import { useReadySession, useSession } from './session-context';
import { useViewHref } from './useViewHref';

const SHORTCUTS_KEY = 'exograph.shortcuts';

/** The current view: accent-soft, a 2px accent bar on its leading edge, weight 600. */
const CURRENT =
  'bg-accent-soft text-accent-soft-fg font-semibold before:absolute before:rounded-full before:bg-accent';

function Sidebar({ hrefOf }: { hrefOf: (path: string) => string }) {
  return (
    <nav aria-label="Views" className="flex flex-col gap-1 p-3">
      {FEATURES.map((feature) => {
        const Icon = feature.icon;
        return (
          <NavLink
            key={feature.id}
            to={hrefOf(feature.path)}
            title={feature.summary}
            className={({ isActive }) =>
              `relative flex min-h-9 items-center gap-3 rounded-md px-3 py-2 text-md transition-colors duration-(--duration-fast) ${
                isActive
                  ? `${CURRENT} before:inset-y-2 before:start-0 before:w-0.5`
                  : 'font-medium text-fg-muted hover:bg-surface-2 hover:text-fg'
              }`
            }
          >
            <Icon />
            <span>{feature.title}</span>
            {feature.badge ? <feature.badge /> : null}
          </NavLink>
        );
      })}
    </nav>
  );
}

/** The sides of the bar past which a tab, or part of one, is out of sight. */
function hiddenTabs(bar: HTMLElement): { left: boolean; right: boolean } {
  const first = bar.firstElementChild?.getBoundingClientRect();
  const last = bar.lastElementChild?.getBoundingClientRect();
  if (!first || !last) return { left: false, right: false };
  const box = bar.getBoundingClientRect();
  // The tabs, not the bar's own padding: an edge is a fraction of a pixel off at some
  // zoom levels, never a whole one.
  return {
    left: Math.min(first.left, last.left) < box.left - 1,
    right: Math.max(first.right, last.right) > box.right + 1,
  };
}

/** The same views, under the top bar on narrow screens, where the sidebar is hidden. */
function TabBar({ hrefOf }: { hrefOf: (path: string) => string }) {
  const { key } = useLocation();
  const bar = useRef<HTMLElement>(null);
  // The bar scrolls sideways: a view reached by a key or the palette may have its tab out
  // of sight, and then nothing on a narrow screen would say where the person is.
  // The same when the window narrows, the bar appears at all, or a badge that comes in
  // late pushes the tabs after it aside.
  useEffect(() => {
    const show = (tab: Element | null | undefined) => {
      tab?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
    };
    const current = () => bar.current?.querySelector('[aria-current="page"]');
    show(current());
    if (!bar.current || typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(() => {
      // The tab the keyboard is on comes first: focus is never left out of sight.
      const focused = document.activeElement;
      show(bar.current?.contains(focused) ? focused : current());
    });
    observer.observe(bar.current);
    for (const tab of bar.current.children) observer.observe(tab);
    return () => {
      observer.disconnect();
    };
  }, [key]);
  // A side with tabs out of sight fades out, so the bar is seen to go on: with seven
  // views a phone shows about four. A side where the tabs end stays sharp.
  const [hidden, setHidden] = useState({ left: false, right: false });
  useEffect(() => {
    const element = bar.current;
    if (!element) return;
    const measure = () => {
      const now = hiddenTabs(element);
      setHidden((was) => (was.left === now.left && was.right === now.right ? was : now));
    };
    element.addEventListener('scroll', measure, { passive: true });
    // Reports once when it starts to observe, and again whenever the bar or a tab changes
    // width: the window, or a badge that comes in late.
    const observer = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(measure);
    observer?.observe(element);
    for (const tab of element.children) observer?.observe(tab);
    return () => {
      element.removeEventListener('scroll', measure);
      observer?.disconnect();
    };
  }, []);
  return (
    // The line and the surface are the frame's, so they do not fade with the tabs.
    <div className="shrink-0 border-b border-line bg-surface md:hidden">
      <nav
        ref={bar}
        aria-label="Views"
        data-more={
          [hidden.left ? 'left' : '', hidden.right ? 'right' : ''].join(' ').trim() || undefined
        }
        // The scroll padding keeps the current tab, when it is brought into sight, clear of
        // a fading edge: 32px, wider than the 24px fade.
        className={`flex scroll-px-8 gap-1 overflow-x-auto p-2 ${
          hidden.left ? 'mask-l-from-[calc(100%-24px)]' : ''
        } ${hidden.right ? 'mask-r-from-[calc(100%-24px)]' : ''}`}
      >
        {FEATURES.map((feature) => {
          const Icon = feature.icon;
          return (
            <NavLink
              key={feature.id}
              to={hrefOf(feature.path)}
              className={({ isActive }) =>
                `relative flex min-h-8 shrink-0 items-center gap-2 rounded-md px-3 py-1 text-sm ${
                  isActive
                    ? `${CURRENT} before:inset-x-2 before:bottom-0 before:h-0.5`
                    : 'font-medium text-fg-muted hover:text-fg'
                }`
              }
            >
              <Icon size={16} />
              {feature.title}
              {feature.badge ? <feature.badge /> : null}
            </NavLink>
          );
        })}
      </nav>
    </div>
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
      className="flex gap-1 rounded-md border border-line-control bg-surface-2 p-1"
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
          className={`grid size-7 place-items-center rounded-sm transition-colors duration-(--duration-fast) ${
            preference === value ? 'bg-surface text-fg shadow-sm' : 'text-fg-muted hover:text-fg'
          }`}
        >
          <Icon size={16} />
        </button>
      ))}
    </div>
  );
}

/** Who is signed in: the actor's name, local or hosted, and how many vaults it reads. */
function Identity() {
  const session = useReadySession();
  const { signOut } = useSession();
  const name = session.caller.actor.replace(/^(person|agent):/, '');
  const vaults = session.vaults.read.length;
  return (
    <div className="flex items-center gap-3">
      <div className="text-right">
        <p className="text-md font-medium text-fg" title={session.caller.actor}>
          {name}
        </p>
        {/* Hidden from sight on narrow screens, never from assistive technology. */}
        <p className="sr-only text-xs text-fg-subtle sm:not-sr-only">
          {session.mode} · {vaults} {vaults === 1 ? 'vault' : 'vaults'}
        </p>
      </div>
      {session.mode === 'hosted' ? (
        <button
          type="button"
          onClick={signOut}
          title="Sign out of this tab"
          className="grid size-8 place-items-center rounded-md text-fg-muted hover:bg-surface-2 hover:text-fg"
        >
          <LogOutIcon size={16} />
          <span className="sr-only">Sign out</span>
        </button>
      ) : null}
    </div>
  );
}

/** Quick capture, one press from every view; only a person has memories to add (spec 1). */
function AddMemory() {
  const session = useReadySession();
  if (!isSinglePerson(session)) return null;
  return (
    <button
      type="button"
      onClick={() => {
        requestCapture({ mode: 'add' });
      }}
      aria-haspopup="dialog"
      title="Add a memory"
      className="flex h-8 min-w-8 items-center justify-center gap-2 rounded-md border border-line-control bg-surface px-2 text-md font-medium text-fg hover:bg-surface-2"
    >
      <PlusIcon size={16} />
      {/* Hidden from sight where the bar is short, never from assistive technology. */}
      <span className="sr-only lg:not-sr-only">Add a memory</span>
    </button>
  );
}

/**
 * In quick capture's place while its code loads, so that the inert frame always has a way
 * out in front of it. Shown once the wait is noticeable. The shell returns the focus.
 */
function CaptureLoading({ onCancel }: { onCancel: () => void }) {
  const panel = useRef<HTMLDivElement>(null);
  const [slow, setSlow] = useState(false);
  useEffect(() => {
    panel.current?.focus();
    const timer = window.setTimeout(() => {
      setSlow(true);
    }, 300);
    return () => {
      window.clearTimeout(timer);
    };
  }, []);
  return (
    <div className="fixed inset-0 z-40 flex items-start justify-center px-4 pt-[12vh]">
      <div
        className={slow ? 'absolute inset-0 bg-overlay' : 'absolute inset-0'}
        onClick={onCancel}
        aria-hidden="true"
      />
      <div
        ref={panel}
        role="dialog"
        aria-modal="true"
        aria-label="Opening quick capture"
        tabIndex={-1}
        onKeyDown={(event) => {
          if (event.key === 'Escape') onCancel();
          if (event.key === 'Tab') {
            // Cancel is its one control.
            event.preventDefault();
            panel.current?.querySelector('button')?.focus();
          }
        }}
        className={
          slow
            ? 'relative flex w-full max-w-[640px] flex-col gap-4 rounded-lg border border-line bg-surface p-6 shadow-lg'
            : ''
        }
      >
        {slow ? (
          <>
            <p className="text-md text-fg">Opening quick capture…</p>
            <LoadingState label="Loading" />
            <Button className="self-end" onClick={onCancel}>
              Cancel
            </Button>
          </>
        ) : null}
      </div>
    </div>
  );
}

function useStoredSwitch(key: string): [boolean, (on: boolean) => void] {
  const [on, setOn] = useState(() => readStored(key, ['on', 'off'], 'on') === 'on');
  const set = useCallback(
    (next: boolean) => {
      setOn(next);
      writeStored(key, next ? 'on' : 'off', 'on');
    },
    [key],
  );
  return [on, set];
}

// A browser's ordinary new tab can start with empty session storage. Opening it
// here gives it a copy, without putting the local token in any link. Drop the
// opener before the new page loads. If pop-ups are blocked, leave the click alone.
function openLocalTab(event: MouseEvent) {
  if (event.defaultPrevented || event.altKey || event.shiftKey) return;
  if (event.button !== 1 && !(event.button === 0 && (event.ctrlKey || event.metaKey))) return;
  if (!(event.target instanceof Element)) return;
  const link = event.target.closest('a[href]');
  if (!(link instanceof HTMLAnchorElement) || link.hasAttribute('download')) return;
  if (link.origin !== window.location.origin || link.protocol !== window.location.protocol) return;
  const tab = window.open('', '_blank');
  if (tab) {
    tab.opener = null;
    tab.location.replace(link.href);
    event.preventDefault();
  }
}

export function Shell() {
  const { mode } = useReadySession();
  useEffect(() => {
    if (mode !== 'local') return;
    document.addEventListener('click', openLocalTab);
    document.addEventListener('auxclick', openLocalTab);
    return () => {
      document.removeEventListener('click', openLocalTab);
      document.removeEventListener('auxclick', openLocalTab);
    };
  }, [mode]);
  const navigate = useNavigate();
  const { pathname, search } = useLocation();
  const { setPreference } = useTheme();
  const hrefOf = useViewHref();
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [mapOpen, setMapOpen] = useState(false);
  const [characterKeys, setCharacterKeys] = useStoredSwitch(SHORTCUTS_KEY);
  const frameOverlayOpen = paletteOpen || mapOpen;
  // Dialogs views open (useOverlay): the keys go quiet, but the frame stays live, since
  // such a dialog is inside it.
  const [viewOverlays, setViewOverlays] = useState(0);
  const registerOverlay = useCallback(() => {
    setViewOverlays((n) => n + 1);
    return () => {
      setViewOverlays((n) => n - 1);
    };
  }, []);
  // Quick capture is the frame's own dialog, beside the frame: counted apart from the
  // views', from the moment it is asked for, so that the frame is inert behind it.
  const [captureOverlays, setCaptureOverlays] = useState(0);
  const registerCapture = useCallback(() => {
    setCaptureOverlays((n) => n + 1);
    return () => {
      setCaptureOverlays((n) => n - 1);
    };
  }, []);
  const captureOpen = captureOverlays > 0;
  const overlayOpen = frameOverlayOpen || captureOpen || viewOverlays > 0;
  // The control that had focus before the first overlay opened. It is read here, before
  // the frame turns inert and the browser blurs it, and gets focus back on close.
  const opener = useRef<Element | null>(null);
  const overlayOpenRef = useRef(frameOverlayOpen);
  useEffect(() => {
    overlayOpenRef.current = frameOverlayOpen;
  }, [frameOverlayOpen]);
  const rememberOpener = useCallback(() => {
    if (!overlayOpenRef.current) opener.current = document.activeElement;
  }, []);

  // The same for quick capture: read when it is asked for, as its form takes focus before
  // the frame hears that it opened. From the palette, it is what the palette opened over.
  const captureOpener = useRef<Element | null>(null);
  const captureOpenRef = useRef(false);
  const [captureLoaded, setCaptureLoaded] = useState(false);
  // A new key drops the request that was waiting for the code.
  const [captureKey, setCaptureKey] = useState(0);
  const captureBox = useRef<HTMLDivElement>(null);
  useEffect(
    () =>
      onCaptureRequest(() => {
        const loaded = () => {
          setCaptureLoaded(true);
        };
        // The same code CaptureHost loads. A failure is CaptureHost's to report.
        import('../compose/QuickCapture').then(loaded, loaded);
        if (captureOpenRef.current) return;
        captureOpener.current = overlayOpenRef.current ? opener.current : document.activeElement;
      }),
    [],
  );
  // As the frame turns live again, not after: the next key may already need the focus.
  useLayoutEffect(() => {
    const closed = captureOpenRef.current && !captureOpen;
    captureOpenRef.current = captureOpen;
    // Not when something else took focus as it closed, as a view it led to does.
    const back = captureOpener.current;
    if (!closed || document.activeElement !== document.body) return;
    if (back instanceof HTMLElement) back.focus();
    // That control may be gone, or hidden: then to the view's heading, as after any change
    // of view.
    if (document.activeElement === document.body) {
      document.querySelector<HTMLElement>('#main h1')?.focus();
    }
  }, [captureOpen]);
  useEffect(() => {
    // Quick capture moved on under the palette or the map, so the control to return to is
    // gone: the focus goes to its dialog, which is still open.
    if (!captureOpen || frameOverlayOpen || document.activeElement !== document.body) return;
    captureBox.current?.querySelector<HTMLElement>('[role="dialog"]')?.focus();
  }, [captureOpen, frameOverlayOpen]);

  const togglePalette = useCallback(() => {
    rememberOpener();
    setMapOpen(false);
    setPaletteOpen((open) => !open);
  }, [rememberOpener]);
  const openPalette = useCallback(() => {
    rememberOpener();
    setPaletteOpen(true);
  }, [rememberOpener]);
  const openKeyboardMap = useCallback(() => {
    rememberOpener();
    setPaletteOpen(false);
    setMapOpen(true);
  }, [rememberOpener]);

  useFrameKeys({
    characterKeys,
    overlayOpen,
    onPalette: togglePalette,
    onSlash: () => {
      const field = document.querySelector<HTMLElement>(`#main [${SEARCH_FIELD}]`);
      if (field && pathname.startsWith('/search')) field.focus();
      else openPalette();
    },
    onHelp: openKeyboardMap,
    chords: Object.fromEntries(
      FEATURES.map((f) => [
        f.chord,
        () => {
          void navigate(hrefOf(f.path));
        },
      ]),
    ),
  });

  const commands = useMemo<Command[]>(
    // Go to (the views), then Actions, then Theme (spec 5).
    () => [
      ...FEATURES.flatMap((f) => f.commands ?? []),
      ...CAPTURE_COMMANDS,
      ...COMPOSE_COMMANDS,
      ...liveCommands(),
      ...BUILTIN_COMMANDS,
    ],
    [],
  );
  const commandsFor = useCallback(
    (query: string) => FEATURES.flatMap((f) => f.commandsFor?.(query) ?? []),
    [],
  );
  const context = useMemo<CommandContext>(
    () => ({
      // A command that asks for a view by its path goes where the sidebar goes.
      navigate: (to) => {
        void navigate(hrefOf(to));
      },
      location: { pathname, search },
      setTheme: setPreference,
      openKeyboardMap,
    }),
    [navigate, hrefOf, pathname, search, setPreference, openKeyboardMap],
  );
  const keyboard = useMemo<KeyboardValue>(
    () => ({ characterKeys, setCharacterKeys, overlayOpen, openKeyboardMap, registerOverlay }),
    [characterKeys, setCharacterKeys, overlayOpen, openKeyboardMap, registerOverlay],
  );
  const captureKeyboard = useMemo<KeyboardValue>(
    () => ({ ...keyboard, registerOverlay: registerCapture }),
    [keyboard, registerCapture],
  );

  return (
    <KeyboardContext.Provider value={keyboard}>
      {/* While an overlay is open, the frame behind it can be neither reached nor read. */}
      <div className="flex h-full" inert={frameOverlayOpen || captureOpen}>
        <a
          href="#main"
          className="sr-only rounded-md bg-surface px-3 py-2 text-md text-fg shadow-md focus:not-sr-only focus:fixed focus:top-2 focus:left-2 focus:z-50"
        >
          Skip to content
        </a>
        <aside className="z-10 hidden w-60 shrink-0 flex-col border-r border-line bg-surface md:flex">
          <div className="flex h-14 shrink-0 items-center gap-3 border-b border-line px-5">
            <LogoMark size={22} className="text-accent" />
            <span className="text-lg font-semibold text-fg">Exograph</span>
          </div>
          <Sidebar hrefOf={hrefOf} />
          <p className="mt-auto border-t border-line p-4 text-sm text-fg-subtle">
            Every line here carries who wrote it, for whom, and on what evidence.
          </p>
        </aside>
        <div className="flex min-w-0 flex-1 flex-col">
          <header className="z-10 flex h-14 shrink-0 items-center gap-3 border-b border-line bg-surface px-4 md:px-6">
            <button
              type="button"
              onClick={togglePalette}
              aria-haspopup="dialog"
              aria-keyshortcuts="Meta+K Control+K"
              className="flex h-9 min-w-0 flex-1 items-center gap-2 rounded-md border border-line-control bg-surface-2 px-3 text-md text-fg-subtle transition-colors duration-(--duration-fast) hover:text-fg-muted md:max-w-md"
            >
              <SearchIcon size={16} className="shrink-0" />
              <span className="flex-1 truncate text-left">Search or jump to…</span>
              <span className="hidden items-center gap-1 sm:flex">
                <Kbd>{modKeyLabel()}</Kbd>
                <Kbd>K</Kbd>
              </span>
            </button>
            <div className="ml-auto flex items-center gap-3">
              <AddMemory />
              <button
                type="button"
                onClick={openKeyboardMap}
                aria-haspopup="dialog"
                aria-keyshortcuts={characterKeys ? 'Shift+?' : undefined}
                title="Keyboard map"
                className="grid size-8 place-items-center rounded-md text-fg-muted hover:bg-surface-2 hover:text-fg"
              >
                <KeyboardIcon />
                <span className="sr-only">Keyboard map</span>
              </button>
              <div className="hidden sm:block">
                <ThemeSwitch />
              </div>
              <Identity />
            </div>
          </header>
          <TabBar hrefOf={hrefOf} />
          <main id="main" tabIndex={-1} className="min-h-0 flex-1 overflow-y-auto">
            <Suspense
              fallback={
                <div className="mx-auto w-full max-w-[1120px] p-4 md:p-6">
                  <LoadingState label="Loading the view" />
                </div>
              }
            >
              <Outlet />
            </Suspense>
          </main>
        </div>
        <LiveHost />
      </div>
      {/* The palette can open over quick capture too, which keeps its draft. */}
      <div ref={captureBox} inert={frameOverlayOpen}>
        <KeyboardContext.Provider value={captureKeyboard}>
          <CaptureHost key={captureKey} />
        </KeyboardContext.Provider>
        {captureOpen && !captureLoaded ? (
          <CaptureLoading
            onCancel={() => {
              setCaptureKey((key) => key + 1);
            }}
          />
        ) : null}
      </div>
      <CommandPalette
        open={paletteOpen}
        onClose={() => {
          setPaletteOpen(false);
        }}
        commands={commands}
        commandsFor={commandsFor}
        context={context}
        returnFocus={opener}
      />
      {mapOpen ? (
        <KeyboardMap
          features={FEATURES}
          onClose={() => {
            setMapOpen(false);
          }}
          returnFocus={opener}
        />
      ) : null}
    </KeyboardContext.Provider>
  );
}
