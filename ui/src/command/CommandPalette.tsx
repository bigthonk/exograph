// The command palette (Cmd+K): a modal dialog with a combobox and its list of
// commands, operated entirely from the keyboard. Up and Down move, Enter runs, Escape
// closes and gives focus back to where it was.

import { useEffect, useId, useMemo, useRef, useState, type KeyboardEvent } from 'react';

import { ArrowRightIcon, SearchIcon } from '../components/icons';
import { Kbd } from '../components/Kbd';
import { WHOLE_MATCH, rankScored } from './match';
import type { Command, CommandContext } from './types';

export interface CommandPaletteProps {
  open: boolean;
  onClose: () => void;
  /** The commands always listed. */
  commands: readonly Command[];
  /** Commands for what was typed. */
  commandsFor?: (query: string) => Command[];
  context: CommandContext;
}

export function CommandPalette({
  open,
  onClose,
  commands,
  commandsFor,
  context,
}: CommandPaletteProps) {
  if (!open) return null;
  return (
    <PaletteDialog
      onClose={onClose}
      commands={commands}
      context={context}
      {...(commandsFor ? { commandsFor } : {})}
    />
  );
}

function PaletteDialog({
  onClose,
  commands,
  commandsFor,
  context,
}: Omit<CommandPaletteProps, 'open'>) {
  const [query, setQuery] = useState('');
  const [active, setActive] = useState(0);
  const input = useRef<HTMLInputElement>(null);
  const list = useRef<HTMLUListElement>(null);
  const restore = useRef<Element | null>(null);
  const listId = useId();
  const titleId = useId();

  // Commands that contain what was typed come first, then what the views offer for it
  // (such as "Search for …"), then commands that match only letter by letter.
  const results = useMemo(() => {
    const ranked = rankScored(commands, query);
    return [
      ...ranked.filter((r) => r.score >= WHOLE_MATCH).map((r) => r.command),
      ...(commandsFor?.(query) ?? []),
      ...ranked.filter((r) => r.score < WHOLE_MATCH).map((r) => r.command),
    ];
  }, [commands, commandsFor, query]);
  const selected = Math.min(active, Math.max(results.length - 1, 0));

  useEffect(() => {
    restore.current = document.activeElement;
    input.current?.focus();
    return () => {
      if (restore.current instanceof HTMLElement) restore.current.focus();
    };
  }, []);

  useEffect(() => {
    list.current
      ?.querySelector<HTMLElement>(`[data-index="${String(selected)}"]`)
      ?.scrollIntoView({ block: 'nearest' });
  }, [selected]);

  const run = (command: Command | undefined) => {
    if (!command) return;
    onClose();
    command.run(context);
  };

  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    switch (event.key) {
      case 'ArrowDown':
        event.preventDefault();
        setActive((selected + 1) % Math.max(results.length, 1));
        break;
      case 'ArrowUp':
        event.preventDefault();
        setActive((selected - 1 + results.length) % Math.max(results.length, 1));
        break;
      case 'Home':
        event.preventDefault();
        setActive(0);
        break;
      case 'End':
        event.preventDefault();
        setActive(Math.max(results.length - 1, 0));
        break;
      case 'Enter':
        event.preventDefault();
        run(results[selected]);
        break;
      case 'Escape':
        event.preventDefault();
        onClose();
        break;
      case 'Tab':
        // Focus stays in the dialog: the input is its one stop.
        event.preventDefault();
        break;
    }
  };

  let lastGroup = '';
  return (
    <div className="fixed inset-0 z-50 flex items-start justify-center px-4 pt-[12vh]">
      <div
        className="absolute inset-0 bg-overlay backdrop-blur-[2px] motion-safe:animate-fade-in"
        onClick={onClose}
        aria-hidden="true"
      />
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        onKeyDown={onKeyDown}
        className="relative w-full max-w-xl overflow-hidden rounded-2xl border border-line bg-surface shadow-lg motion-safe:animate-pop-in"
      >
        <h2 id={titleId} className="sr-only">
          Command palette
        </h2>
        <div className="flex items-center gap-3 border-b border-line px-4">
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
            className="h-13 w-full bg-transparent text-[15px] text-fg outline-none placeholder:text-fg-subtle"
            value={query}
            onChange={(event) => {
              setQuery(event.target.value);
              setActive(0);
            }}
            spellCheck={false}
            autoComplete="off"
          />
          <Kbd>Esc</Kbd>
        </div>
        <ul
          ref={list}
          id={listId}
          role="listbox"
          aria-label="Commands"
          className="max-h-[52vh] overflow-y-auto p-2"
        >
          {results.length === 0 ? (
            <li className="px-3 py-8 text-center text-sm text-fg-muted" role="presentation">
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
                    className="px-3 pt-2.5 pb-1 text-[11px] font-semibold tracking-wide text-fg-subtle uppercase"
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
                    if (!isActive) setActive(index);
                  }}
                  onClick={() => {
                    run(command);
                  }}
                  className={`flex cursor-pointer items-center gap-3 rounded-lg px-3 py-2.5 text-sm ${isActive ? 'bg-accent-soft text-accent-soft-fg' : 'text-fg'}`}
                >
                  {Icon ? (
                    <Icon className={isActive ? '' : 'text-fg-muted'} />
                  ) : (
                    <span className="w-[18px]" />
                  )}
                  <span className="min-w-0 flex-1 truncate">
                    {command.title}
                    {command.subtitle ? (
                      <span className="ml-2 text-xs text-fg-muted">{command.subtitle}</span>
                    ) : null}
                  </span>
                  {isActive ? <ArrowRightIcon size={16} /> : null}
                </div>
              </li>
            );
          })}
        </ul>
        <div className="flex items-center gap-4 border-t border-line bg-surface-2/60 px-4 py-2 text-xs text-fg-muted">
          <span className="flex items-center gap-1.5">
            <Kbd>↑</Kbd>
            <Kbd>↓</Kbd> to move
          </span>
          <span className="flex items-center gap-1.5">
            <Kbd>↵</Kbd> to run
          </span>
        </div>
      </div>
    </div>
  );
}
