// The command palette (Cmd+K, design spec section 5): a modal dialog with a combobox
// and its list of commands, operated entirely from the keyboard. Up and Down move and
// wrap, Home and End jump, Page Up and Page Down scroll, Enter runs, Escape closes and gives
// focus back.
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
import { useLocalDay } from '../briefing/rediscovery/day';
import { Dialog } from '../components/Dialog';
import { ArrowRightIcon, SearchIcon } from '../components/icons';
import { Kbd } from '../components/Kbd';
import { SupersededMark } from '../provenance/chips';
import { hitReplaced, hitsDay } from '../search/filters';
import { parseTypedQuery } from '../search/grammar';
import { hitPlace, hitTitle, inspectHref, isNoteLoc } from '../search/loc';
import { WHOLE_MATCH, rankScored } from './match';
import { inspectNoteHref, recentNotes, rememberNote, subscribeRecent } from './recent';
import type { Command, CommandContext } from './types';
import { useCitation } from './useCitation';
import { usePaletteHits } from './usePaletteHits';
import { hitWords, type HitWords } from './words';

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
  const { pathname, key: entry } = useLocation();
  const [params] = useSearchParams();
  // The view switcher carries the selection through Atlas without the Inspector's
  // via parameter. For Back/Forward, retain only the opaque history keys of
  // those visits, not a second list of note names.
  const fromCitation = useRef<string | null>(null);
  const privateEntries = useRef(new Set<string>());
  useEffect(() => {
    const vault = params.get('vault');
    const note = params.get('note');
    if (!vault || !note) return;
    const key = JSON.stringify([vault, note]);
    if (
      params.get('via') === 'citation' ||
      privateEntries.current.has(entry) ||
      fromCitation.current === key
    ) {
      privateEntries.current.add(entry);
      fromCitation.current = key;
      return;
    }
    if (pathname.startsWith('/atlas')) fromCitation.current = null;
    if (!pathname.startsWith('/inspect')) return;
    fromCitation.current = null;
    rememberNote({
      vault,
      note,
      title: note.split('/').pop()?.replace(/\.md$/i, '') ?? note,
    });
  }, [pathname, params, entry]);
}

function useRecent() {
  return useSyncExternalStore(subscribeRecent, recentNotes, recentNotes);
}

/** "45 seconds", "1 minute", "2 minutes 5 seconds". */
function seconds(total: number): string {
  const unit = (n: number, one: string) => `${String(n)} ${one}${n === 1 ? '' : 's'}`;
  const minutes = Math.floor(total / 60);
  const rest = total % 60;
  if (minutes === 0) return unit(rest, 'second');
  return rest === 0
    ? unit(minutes, 'minute')
    : `${unit(minutes, 'minute')} ${unit(rest, 'second')}`;
}

function noteCommand(
  hit: Hit,
  { words, whole }: HitWords,
  asOf: string,
  day: string | undefined,
  index: number,
): Command | null {
  if (!isNoteLoc(hit.loc)) return null;
  const href = inspectHref(hit, asOf);
  if (!href) return null;
  const vault = hit.loc.vault;
  const note = hit.loc.note;
  const lineId = hit.loc.line_id;
  const title = hitTitle(hit);
  const provenance = hit.line ? (hit.line.provenance ?? 'no provenance tag') : undefined;
  const kind = hit.line?.author.kind ?? hit.by?.kind;
  const { superseded, later } = hitReplaced(hit, day);
  // What the line says tells one hit from the next; a hit on the note itself has only its name.
  const about = [
    later && !asOf ? `Will be replaced from ${later}` : undefined,
    words ? title : undefined,
    hitPlace(hit),
    kind === 'ai' ? 'AI' : kind,
    provenance,
  ].filter(Boolean);
  return {
    id: `note:${vault}:${note}:${lineId ?? `${title}:${String(index)}`}`,
    title: words || title,
    group: 'Notes',
    subtitle: about.join(' · '),
    wrap: whole ? 'whole' : 'short',
    superseded,
    icon: SearchIcon,
    run: ({ navigate }) => {
      rememberNote({ vault, note, title });
      navigate(href);
    },
  };
}

/** A row that wraps: its title, a note hit's own words, then the rest on a line of its own. */
function WrappedRow({ command, active }: { command: Command; active: boolean }) {
  return (
    <>
      <span className={command.wrap === 'short' ? 'line-clamp-3 sm:line-clamp-2' : 'block'}>
        {command.title}
      </span>
      <span className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-sm">
        {command.superseded ? <SupersededMark /> : null}
        <span className={`min-w-0 wrap-anywhere ${active ? '' : 'text-fg-muted'}`}>
          {command.subtitle}
        </span>
      </span>
      {command.preview ? (
        <span className="mt-2 block border-l-2 border-current pl-3 text-sm whitespace-pre-wrap wrap-anywhere">
          {command.preview}
        </span>
      ) : null}
    </>
  );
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
  const citation = useCitation(query, onClose);
  const live = usePaletteHits(query, !citation && query.trim().length > 0);
  const paused = live.wait > 0;
  // Which lines still hold changes at midnight, with the palette open.
  useLocalDay();
  const asOf = parseTypedQuery(query).as_of;
  const day = hitsDay(live.hits, asOf);

  const results = useMemo(() => {
    if (citation) return citation;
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
    const words = hitWords(live.hits);
    const hits = live.hits
      .map((hit, index) =>
        noteCommand(hit, words[index] ?? { words: '', whole: false }, asOf, day, index),
      )
      .filter((command): command is Command => command !== null);
    // One row for a failed search: the server's message, and its code. While the
    // server's Retry-After runs, the row says search is paused, in words that do not
    // change each second, and does nothing. When a retry can help (spec 9), choosing it
    // searches again; otherwise it only shows the message.
    const error = live.error;
    const retryable =
      error !== undefined &&
      (error.code === 'network' ||
        error.code === 'not_indexed' ||
        error.status >= 500 ||
        error.status === 429);
    const errorRow: Command[] = error
      ? [
          {
            id: 'search.error',
            title: error.message,
            group: 'Notes',
            subtitle: paused
              ? `${error.code} · Paused: the server asked to wait ${seconds(live.total ?? 0)}; you can search again then.`
              : retryable
                ? `${error.code} · Choose to search again`
                : error.code,
            run: live.retry,
            stayOpen: true,
            disabled: paused || !retryable,
            wrap: 'whole',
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
  }, [
    asOf,
    citation,
    commands,
    commandsFor,
    day,
    live.error,
    live.hits,
    live.retry,
    live.total,
    paused,
    query,
    recent,
  ]);
  const found = results.findIndex((row) => row.id === activeId);
  const selected = found >= 0 ? found : 0;

  useEffect(() => {
    list.current
      ?.querySelector<HTMLElement>(`[data-index="${String(selected)}"]`)
      ?.scrollIntoView({ block: 'nearest' });
  }, [selected]);

  const run = (command: Command | undefined) => {
    if (!command || command.disabled) return;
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
      case 'PageDown':
      case 'PageUp':
        // A row may be taller than the list: this reads the rest of it.
        event.preventDefault();
        if (list.current) {
          const page = list.current.clientHeight * 0.8;
          list.current.scrollTop += event.key === 'PageDown' ? page : -page;
        }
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
          className="my-2 min-h-9 w-full rounded-md bg-transparent px-2 py-1 text-md text-fg placeholder:text-fg-subtle focus-visible:-outline-offset-2"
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
          const heading = command.group !== results[index - 1]?.group ? command.group : null;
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
                aria-disabled={command.disabled || undefined}
                data-index={index}
                onMouseMove={() => {
                  if (!isActive) setActiveId(command.id);
                }}
                onClick={() => {
                  run(command);
                }}
                className={`flex min-h-10 items-center gap-3 rounded-md px-3 py-2 text-md ${command.disabled ? 'cursor-default' : 'cursor-pointer'} ${isActive ? 'bg-accent-soft text-accent-soft-fg' : command.disabled ? 'text-fg-muted' : 'text-fg'}`}
              >
                {Icon ? (
                  <Icon className={isActive ? '' : 'text-fg-muted'} />
                ) : (
                  <span className="w-[18px]" />
                )}
                <span className={`min-w-0 flex-1 ${command.wrap ? 'break-words' : 'truncate'}`}>
                  {command.wrap ? (
                    <WrappedRow command={command} active={isActive} />
                  ) : (
                    <>
                      {command.title}
                      {command.subtitle ? (
                        <span className={`ml-2 text-sm ${isActive ? '' : 'text-fg-muted'}`}>
                          {command.subtitle}
                        </span>
                      ) : null}
                    </>
                  )}
                </span>
                {/* A row that wraps keeps the arrow's room, so moving to it moves no other row. */}
                {isActive || command.wrap ? (
                  <ArrowRightIcon
                    size={16}
                    className={isActive ? 'shrink-0' : 'invisible shrink-0'}
                  />
                ) : null}
              </div>
            </li>
          );
        })}
      </ul>
      {/* Announce a citation response or the end of the server's wait (spec 9). */}
      <p role="status" className="sr-only">
        {citation?.[0]?.title ?? (live.resumed ? 'You can search again now.' : '')}
      </p>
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
