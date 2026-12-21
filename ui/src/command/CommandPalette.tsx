// The command palette (Cmd+K, design spec section 5): a modal dialog with a combobox
// and its list of commands, operated entirely from the keyboard. Up and Down move and
// wrap, Home and End jump, Enter runs, Escape closes and gives focus back.
// Empty query lists recent notes first. A typed query adds live note hits after
// "Search for …", and one error row if search fails.

import {
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
  type KeyboardEvent,
  type RefObject,
} from 'react';
import { useLocation, useSearchParams } from 'react-router';

import type { Hit } from '../api/generated';
import { Dialog } from '../components/Dialog';
import { ArrowRightIcon, SearchIcon } from '../components/icons';
import { Kbd } from '../components/Kbd';
import { parseTypedQuery } from '../search/grammar';
import { hitPlace, hitTitle, inspectHref, isNoteLoc } from '../search/loc';
import { WHOLE_MATCH, rankScored } from './match';
import { inspectNoteHref, recentNotes, rememberNote, subscribeRecent } from './recent';
import type { Command, CommandContext } from './types';
import { usePaletteHits } from './usePaletteHits';

export interface CommandPaletteProps {
  open: boolean;
  onClose: () => void;
  /** The commands always listed. */
  commands: readonly Command[];
  /** Commands for what was typed. */
  commandsFor?: (query: string) => Command[];
  context: CommandContext;
  /** The control to give focus back to on close (see Dialog). */
  returnFocus?: RefObject<Element | null>;
}

export function CommandPalette({
  open,
  onClose,
  commands,
  commandsFor,
  context,
  returnFocus,
}: CommandPaletteProps) {
  useRememberOpenedNotes();
  if (!open) return null;
  return (
    <PaletteDialog
      onClose={onClose}
      commands={commands}
      context={context}
      {...(commandsFor ? { commandsFor } : {})}
      {...(returnFocus ? { returnFocus } : {})}
    />
  );
}

function useRememberOpenedNotes() {
  const { pathname } = useLocation();
  const [params] = useSearchParams();
  useEffect(() => {
    if (!pathname.startsWith('/inspect')) return;
    const vault = params.get('vault');
    const note = params.get('note');
    if (!vault || !note) return;
    rememberNote({
      vault,
      note,
      title: note.split('/').pop()?.replace(/\.md$/i, '') ?? note,
    });
  }, [pathname, params]);
}

function useRecent() {
  return useSyncExternalStore(subscribeRecent, recentNotes, recentNotes);
}

function noteCommand(hit: Hit, asOf: string, index: number): Command | null {
  if (!isNoteLoc(hit.loc)) return null;
  const href = inspectHref(hit, asOf);
  if (!href) return null;
  const vault = hit.loc.vault;
  const note = hit.loc.note;
  const lineId = hit.loc.line_id;
  const title = hitTitle(hit);
  const provenance = hit.line ? (hit.line.provenance ?? 'no provenance tag') : undefined;
  const kind = hit.line?.author.kind ?? hit.by?.kind;
  const snippet = hit.text?.[0];
  const bits = [hitPlace(hit), kind === 'ai' ? 'AI' : kind, provenance, snippet].filter(Boolean);
  return {
    id: `note:${vault}:${note}:${lineId ?? `${title}:${String(index)}`}`,
    title,
    group: 'Notes',
    subtitle: bits.join(' · '),
    icon: SearchIcon,
    run: ({ navigate }) => {
      rememberNote({ vault, note, title });
      navigate(href);
    },
  };
}

function PaletteDialog({
  onClose,
  commands,
  commandsFor,
  context,
  returnFocus,
}: Omit<CommandPaletteProps, 'open'>) {
  const [query, setQuery] = useState('');
  const [activeId, setActiveId] = useState<string | null>(null);
  const input = useRef<HTMLInputElement>(null);
  const list = useRef<HTMLUListElement>(null);
  const listId = useId();
  const recent = useRecent();
  const live = usePaletteHits(query, query.trim().length > 0);

  const results = useMemo(() => {
    const typed = query.trim();
    if (!typed) {
      const recents: Command[] = recent.map((note) => ({
        id: `recent:${note.vault}:${note.note}`,
        title: note.title,
        group: 'Notes',
        subtitle: note.vault,
        icon: SearchIcon,
        run: ({ navigate }) => {
          navigate(inspectNoteHref(note));
        },
      }));
      return [...recents, ...commands];
    }
    const ranked = rankScored(commands, query);
    const asOf = parseTypedQuery(query).as_of;
    const hits = live.hits
      .map((hit, index) => noteCommand(hit, asOf, index))
      .filter((command): command is Command => command !== null);
    const errorRow: Command[] = live.error
      ? [
          {
            id: 'search.error',
            title: live.error.message,
            group: 'Notes',
            subtitle: live.error.code,
            run: () => undefined,
            stayOpen: true,
          },
        ]
      : [];
    return [
      ...ranked.filter((r) => r.score >= WHOLE_MATCH).map((r) => r.command),
      ...(commandsFor?.(query) ?? []),
      ...hits,
      ...errorRow,
      ...ranked.filter((r) => r.score < WHOLE_MATCH).map((r) => r.command),
    ];
  }, [commands, commandsFor, live.error, live.hits, query, recent]);
  const found = results.findIndex((row) => row.id === activeId);
  const selected = found >= 0 ? found : 0;

  useEffect(() => {
    list.current
      ?.querySelector<HTMLElement>(`[data-index="${String(selected)}"]`)
      ?.scrollIntoView({ block: 'nearest' });
  }, [selected]);

  const run = (command: Command | undefined) => {
    if (!command) return;
    if (!command.stayOpen) onClose();
    command.run(context);
  };

  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    const count = Math.max(results.length, 1);
    switch (event.key) {
      case 'ArrowDown':
        event.preventDefault();
        setActiveId(results[(selected + 1) % count]?.id ?? null);
        break;
      case 'ArrowUp':
        event.preventDefault();
        setActiveId(results[(selected - 1 + count) % count]?.id ?? null);
        break;
      case 'Home':
        event.preventDefault();
        setActiveId(results[0]?.id ?? null);
        break;
      case 'End':
        event.preventDefault();
        setActiveId(results[count - 1]?.id ?? null);
        break;
      case 'Enter':
        event.preventDefault();
        run(results[selected]);
        break;
      case 'Tab':
        // The input is the palette's one tab stop; arrows move the list (section 7).
        event.preventDefault();
        break;
    }
  };

  let lastGroup = '';
  return (
    <Dialog
      title="Command palette"
      hideTitle
      onClose={onClose}
      initialFocus={input}
      onKeyDown={onKeyDown}
      {...(returnFocus ? { returnFocus } : {})}
    >
      <div className="flex items-center gap-2 border-b border-line px-4">
        <SearchIcon className="shrink-0 text-fg-subtle" />
        <input
          ref={input}
          role="combobox"
          aria-expanded="true"
          aria-controls={listId}
          aria-autocomplete="list"
          aria-activedescendant={results.length > 0 ? `${listId}-${String(selected)}` : undefined}
          aria-label="Search commands, views and notes"
          placeholder="Search or jump to…"
          className="my-2 h-9 w-full rounded-md bg-transparent px-2 text-md text-fg placeholder:text-fg-subtle focus-visible:-outline-offset-2"
          value={query}
          onChange={(event) => {
            setQuery(event.target.value);
            setActiveId(null);
          }}
          spellCheck={false}
          autoComplete="off"
        />
      </div>
      <ul
        ref={list}
        id={listId}
        role="listbox"
        aria-label="Commands"
        className="min-h-0 flex-1 overflow-y-auto p-2"
      >
        {results.length === 0 ? (
          <li className="px-3 py-8 text-center text-md text-fg-muted" role="presentation">
            Nothing matches “{query}”.
          </li>
        ) : null}
        {results.map((command, index) => {
          const heading = command.group !== lastGroup ? command.group : null;
          lastGroup = command.group;
          const Icon = command.icon;
          const isActive = index === selected;
          return (
            <li key={command.id} role="presentation">
              {heading ? (
                <div
                  role="presentation"
                  className="px-3 pt-3 pb-1 text-xs text-fg-subtle uppercase"
                >
                  {heading}
                </div>
              ) : null}
              <div
                id={`${listId}-${String(index)}`}
                role="option"
                aria-selected={isActive}
                data-index={index}
                onMouseMove={() => {
                  if (!isActive) setActiveId(command.id);
                }}
                onClick={() => {
                  run(command);
                }}
                className={`flex min-h-10 cursor-pointer items-center gap-3 rounded-md px-3 py-2 text-md ${isActive ? 'bg-accent-soft text-accent-soft-fg' : 'text-fg'}`}
              >
                {Icon ? (
                  <Icon className={isActive ? '' : 'text-fg-muted'} />
                ) : (
                  <span className="w-[18px]" />
                )}
                <span className="min-w-0 flex-1 truncate">
                  {command.title}
                  {command.subtitle ? (
                    <span className={`ml-2 text-sm ${isActive ? '' : 'text-fg-muted'}`}>
                      {command.subtitle}
                    </span>
                  ) : null}
                </span>
                {isActive ? <ArrowRightIcon size={16} /> : null}
              </div>
            </li>
          );
        })}
      </ul>
      <div className="flex flex-wrap items-center gap-4 border-t border-line bg-surface-2 px-4 py-2 text-sm text-fg-muted">
        <span className="flex items-center gap-1">
          <Kbd>↑</Kbd>
          <Kbd>↓</Kbd> to move
        </span>
        <span className="flex items-center gap-1">
          <Kbd>↵</Kbd> to run
        </span>
        <span className="flex items-center gap-1">
          <Kbd>Esc</Kbd> to close
        </span>
      </div>
    </Dialog>
  );
}
