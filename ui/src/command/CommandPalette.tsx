// The command palette (Cmd+K, design spec section 5): a modal dialog with a combobox
// and its list of commands, operated entirely from the keyboard. Up and Down move and
// wrap, Home and End jump, Enter runs, Escape closes and gives focus back.

import {
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent,
  type RefObject,
} from 'react';

import { Dialog } from '../components/Dialog';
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

function PaletteDialog({
  onClose,
  commands,
  commandsFor,
  context,
  returnFocus,
}: Omit<CommandPaletteProps, 'open'>) {
  const [query, setQuery] = useState('');
  const [active, setActive] = useState(0);
  const input = useRef<HTMLInputElement>(null);
  const list = useRef<HTMLUListElement>(null);
  const listId = useId();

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
    const count = Math.max(results.length, 1);
    switch (event.key) {
      case 'ArrowDown':
        event.preventDefault();
        setActive((selected + 1) % count);
        break;
      case 'ArrowUp':
        event.preventDefault();
        setActive((selected - 1 + count) % count);
        break;
      case 'Home':
        event.preventDefault();
        setActive(0);
        break;
      case 'End':
        event.preventDefault();
        setActive(count - 1);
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
            setActive(0);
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
                  if (!isActive) setActive(index);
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
