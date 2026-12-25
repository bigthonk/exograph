// What a project keeps coming back to, and where its evidence is thin for what it asks:
// the panel over themes.ts and gaps.ts. It draws from one reading that was made with the
// viewer's own access, calls nothing and writes nothing to a vault. Every claim comes
// with the lines behind it and the rule it was made by. A person can dismiss a theme or
// a gap, and exclude a topic; choices.ts keeps that in this browser.

import {
  useCallback,
  useEffect,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from 'react';
import { Link } from 'react-router';

import { Button } from '../../components/Button';
import { LINK, LineText } from '../../provenance';
import type { Loaded } from '../load';
import { evidenceHref } from '../links';
import { scopeKey, scopeName } from '../scope';
import {
  dismissGap,
  dismissTheme,
  excludeTopic,
  includeTopic,
  isGapDismissed,
  isThemeDismissed,
  keysOf,
  restoreGap,
  restoreTheme,
  useChoices,
  type Choices,
} from './choices';
import {
  findGaps,
  isPartial,
  type Checklist,
  type Evidence,
  type EvidenceGap,
  type Expectation,
  type Verdict,
} from './gaps';
import type { Origin } from './lines';
import { MIN_DAYS, findThemes, type Example, type Theme } from './themes';

export interface ThemesPanelProps {
  /** One reading of the project (`loadProject`, ../load.ts), made as this viewer. */
  loaded: Loaded;
  /** Who is signed in, and the vaults they may read now (`session.vaults.read`). */
  viewer: { actor: string; readable: readonly string[] };
  /** The day the briefing shows, `YYYY-MM-DD`. */
  day: string;
  /** Checklists to hold the evidence against. Keep the array between renders. */
  checklists?: readonly Checklist[];
}

/** How many cards, and how many lines of a card, are shown before a person asks for more. */
const CARDS = 6;
const LINES = 3;

const count = (n: number, one: string, many = `${one}s`) => `${String(n)} ${n === 1 ? one : many}`;

function originText(origin: Origin): string {
  switch (origin.kind) {
    case 'source':
      return `cites “${origin.title}”`;
    case 'code':
      return `cites code in ${origin.title}`;
    case 'lost':
      return `cites “${origin.title}”, which was not found`;
    case 'person':
      return 'a person’s own words, citing no source';
    case 'agent':
      return 'an agent’s own line, citing no source that was found';
    case 'unnamed':
      return 'names neither a source nor a writer';
  }
}

function LineLink({ line, children }: { line: Example; children?: ReactNode }) {
  return (
    <div className="min-w-0 text-sm text-fg-muted">
      <Link to={evidenceHref(line)} className={LINK}>
        <LineText text={line.words} struck={line.replaced} />
      </Link>
      <p className="tabular-nums">
        {line.day ?? 'No day'}, in “{line.title}”{line.replaced ? ', replaced since' : ''}
        {children}
      </p>
    </div>
  );
}

/** The first few of a list, and the rest behind a disclosure. */
function Few({ items, rest }: { items: ReactNode[]; rest: (hidden: number) => string }) {
  if (items.length === 0) return null;
  const hidden = items.slice(LINES);
  return (
    <>
      <ul className="mt-2 flex flex-col gap-2">{items.slice(0, LINES)}</ul>
      {hidden.length > 0 ? (
        <details className="mt-2">
          <summary className="cursor-pointer text-sm text-fg">{rest(hidden.length)}</summary>
          <ul className="mt-2 flex flex-col gap-2">{hidden}</ul>
        </details>
      ) : null}
    </>
  );
}

function ThemeCard({
  theme,
  headingId,
  onDismiss,
  onExclude,
}: {
  theme: Theme;
  headingId: string;
  onDismiss: () => void;
  onExclude: () => void;
}) {
  const { label, near, days, first, last, occasions, lines, repeats } = theme;
  const newest =
    occasions
      .flatMap((o) => o.lines.map((line) => line.day ?? ''))
      .sort()
      .pop() ?? '';
  return (
    <article
      aria-labelledby={headingId}
      className="min-w-0 rounded-lg border border-line bg-surface p-4"
    >
      <h4 id={headingId} className="text-md font-medium break-words text-fg">
        {label}
      </h4>
      <p className="mt-1 text-md text-fg-muted">
        On {String(days)} separate days from {first} to {last}, from{' '}
        {count(occasions.length, 'separate source')}. {count(lines, 'line')}{' '}
        {lines === 1 ? 'has' : 'have'} “{label}”
        {repeats > 0
          ? `; ${count(repeats, 'more line')} ${repeats === 1 ? 'repeats' : 'repeat'} one of these and ${repeats === 1 ? 'is' : 'are'} not counted`
          : ''}
        .
        {newest > last
          ? ` The newest of them is from ${newest}, by a source that had the topic before.`
          : ''}
        {near.length > 0 ? ` Mostly in the same lines: ${near.join(', ')}.` : ''}
      </p>
      <Few
        items={occasions.map(({ origin, lines: [line, ...others] }) => (
          <li key={origin.key}>
            {line ? <LineLink line={line}>. {sentence(originText(origin))}</LineLink> : null}
            {others.length > 0 ? (
              <details className="mt-1 ml-4">
                <summary className="cursor-pointer text-sm text-fg">
                  {count(others.length, 'later line')} from the same
                </summary>
                <ul className="mt-1 flex flex-col gap-2">
                  {others.map((other) => (
                    <li key={`${other.note}\n${other.line}`}>
                      <LineLink line={other}>.</LineLink>
                    </li>
                  ))}
                </ul>
              </details>
            ) : null}
          </li>
        ))}
        rest={(n) => count(n, 'earlier source')}
      />
      <div className="mt-3 flex flex-wrap gap-2">
        <Button aria-label={`Dismiss ${label}`} onClick={onDismiss}>
          Dismiss
        </Button>
        <Button variant="ghost" aria-label={`Exclude this topic: ${label}`} onClick={onExclude}>
          Exclude this topic
        </Button>
      </div>
    </article>
  );
}

function sentence(text: string): string {
  return `${text.charAt(0).toUpperCase()}${text.slice(1)}.`;
}

const VERDICTS: ReadonlyArray<{ verdict: Verdict; title: string }> = [
  { verdict: 'missing', title: 'Missing material' },
  { verdict: 'stale', title: 'Stale evidence' },
  { verdict: 'thin', title: 'Too few sources' },
  { verdict: 'unknown', title: 'Cannot tell yet' },
];

function askedBy(expectation: Expectation): string {
  const { from, kind } = expectation;
  if ('checklist' in from) return `On the checklist “${from.checklist}”`;
  return `${kind === 'goal' ? 'A goal' : 'An open question'} in “${from.title}”`;
}

function verdictText({ verdict, expectation, sources, lines, unshown }: EvidenceGap): string {
  switch (verdict) {
    case 'missing':
      return 'No line in this project’s notes is about it.';
    case 'unknown':
      return 'No line that was read is about it. Not everything was read, so there may be one.';
    case 'stale':
      return lines.length + unshown === 1
        ? 'One line is about it, and it does not count today.'
        : `${String(lines.length + unshown)} lines are about it, and none counts today.`;
    case 'thin':
      return `Lines that count come from ${String(sources.length)} of the ${count(expectation.needs, 'separate source')} it needs.`;
  }
}

function lookedFor({ words, enough }: Expectation): string {
  if (enough === 0) return 'It has no word to look for: these lines point at it.';
  return words.length === enough
    ? `Looked for lines with ${words.length === 1 ? 'the word' : 'all of the words'} ${words.join(', ')}.`
    : `Looked for lines with at least ${String(enough)} of the words ${words.join(', ')}.`;
}

function EvidenceLine({ line }: { line: Evidence }) {
  return (
    <li>
      <LineLink line={line}>. {line.why ? `Does not count: ${line.why}.` : 'Counts.'}</LineLink>
    </li>
  );
}

function GapCard({
  gap,
  headingId,
  partial,
  onDismiss,
}: {
  gap: EvidenceGap;
  headingId: string;
  partial: boolean;
  onDismiss: () => void;
}) {
  const { expectation, verdict, lines, unshown } = gap;
  const { from, text } = expectation;
  return (
    <article
      aria-labelledby={headingId}
      className="min-w-0 rounded-lg border border-line bg-surface p-4"
    >
      <h5 id={headingId} className="text-md font-medium break-words text-fg">
        {'line' in from ? (
          <Link to={evidenceHref(from)} className={LINK}>
            <LineText text={text} />
          </Link>
        ) : (
          text
        )}
      </h5>
      <p className="mt-1 text-md text-fg-muted">
        {askedBy(expectation)}. {verdictText(gap)}
        {partial && verdict !== 'unknown' ? ' Not everything was read, so there may be more.' : ''}
      </p>
      <p className="mt-1 text-sm text-fg-muted">
        {lookedFor(expectation)}
        {unshown > 0
          ? ` ${count(unshown, 'line')} about it ${unshown === 1 ? 'has' : 'have'} a topic you excluded and ${unshown === 1 ? 'is' : 'are'} not shown.`
          : ''}
      </p>
      <Few
        items={lines.map((line) => (
          <EvidenceLine key={`${line.note}\n${line.line}`} line={line} />
        ))}
        rest={(n) => count(n, 'more line')}
      />
      <div className="mt-3">
        <Button aria-label={`Dismiss the gap: ${text}`} onClick={onDismiss}>
          Dismiss
        </Button>
      </div>
    </article>
  );
}

/** A list of cards, the first few until a person asks for all of them. */
function Cards<T>({
  label,
  items,
  card,
}: {
  label: string;
  items: readonly T[];
  card: (item: T, i: number) => ReactNode;
}) {
  const [all, setAll] = useState(false);
  return (
    <>
      <ul aria-label={label} className="flex flex-col gap-3">
        {(all ? items : items.slice(0, CARDS)).map(card)}
      </ul>
      {items.length > CARDS ? (
        <Button
          variant="ghost"
          className="mt-3"
          aria-expanded={all}
          onClick={() => {
            setAll(!all);
          }}
        >
          {all ? 'Show fewer' : `Show ${String(items.length - CARDS)} more`}
        </Button>
      ) : null}
    </>
  );
}

function Method() {
  return (
    <details className="mt-4">
      <summary className="cursor-pointer text-md text-fg">How this is worked out</summary>
      <ul className="mt-2 flex list-disc flex-col gap-1 pl-5 text-sm text-fg-muted">
        <li>
          A topic is a word, or two words next to each other, that is in lines from at least{' '}
          {String(MIN_DAYS)} separate days, each with a source of its own. It is a count of words,
          not a reading of what they mean, and says nothing about the people who wrote them.
        </li>
        <li>
          Lines that share two thirds of their words count once, whatever their numbers and dates.
          So does a source, however many lines cite it, and everything one agent wrote without a
          source or a word on where a person said it.
        </li>
        <li>
          Evidence is held only against a goal or an open question written in the project, or a
          checklist. A line is about one of these when it has enough of its words or points at it.
          That does not say the line answers it.
        </li>
        <li>
          A line counts as evidence when it is in effect today and cites a source that was found or
          code that has not changed, or is a person’s own statement and says where it was made. A
          hunch does not count.
        </li>
        <li>Only notes you can read are looked at, and of a source only that a line cites it.</li>
      </ul>
    </details>
  );
}

/** Recurring topics and evidence gaps of one project. */
export function ThemesPanel(props: ThemesPanelProps) {
  const { loaded, viewer } = props;
  // A control can go with its card: by its own press, in another tab, when the project is
  // read again, or with the viewer's access. The focus it had goes to what the panel shows
  // first: its heading, or why it shows nothing.
  const root = useRef<HTMLDivElement>(null);
  const focused = useRef<Element>(null);
  const keepFocus = useCallback(() => {
    if (focused.current?.isConnected !== false) return;
    focused.current = null;
    if (document.activeElement !== document.body) return;
    root.current?.querySelector<HTMLElement>('[tabindex="-1"]')?.focus();
  }, []);
  useLayoutEffect(keepFocus);
  return (
    <div
      ref={root}
      className="min-w-0"
      onFocus={(event) => {
        focused.current = event.target;
      }}
      onBlur={() => {
        focused.current = null;
      }}
    >
      {viewer.readable.includes(loaded.scope.vault) ? (
        // Another person or project starts afresh: no notice or open list is carried over.
        <Panel
          key={`${viewer.actor}\n${scopeKey(loaded.scope)}`}
          {...props}
          keepFocus={keepFocus}
        />
      ) : (
        // The reading may be older than the viewer's access: nothing of it is shown.
        <p role="alert" tabIndex={-1} className="text-md text-fg">
          That is not in a vault you can read.
        </p>
      )}
    </div>
  );
}

/** What a press on Dismiss or Exclude did, and what it was pressed for. */
type Notice = {
  text: string;
  undo: (choices: Choices) => Choices;
} & ({ dismissed: Theme } | { excluded: Theme } | { gap: EvidenceGap });

/**
 * Whether the choice still does what its notice says. A dismissal is held against the
 * finding as it is now, by any of its names: the project may have been read again since.
 * One that is not found now is as it was dismissed.
 */
function stillHolds(
  notice: Notice,
  choices: Choices,
  themes: readonly Theme[],
  gaps: readonly EvidenceGap[],
): boolean {
  if ('excluded' in notice) {
    return choices.excluded.some(([key]) => key === notice.excluded.key);
  }
  if ('dismissed' in notice) {
    const { dismissed } = notice;
    const now = themes.find((theme) => keysOf(theme).has(dismissed.key));
    return isThemeDismissed(choices, now ?? dismissed);
  }
  const { gap } = notice;
  const now = gaps.find(({ expectation }) => keysOf(expectation).has(gap.expectation.key));
  return isGapDismissed(choices, now ?? gap);
}

function Panel({
  loaded,
  viewer,
  day,
  checklists,
  keepFocus,
}: ThemesPanelProps & { keepFocus: () => void }) {
  const id = useId();
  const { choices, update } = useChoices(viewer.actor, loaded.scope.vault);
  // By value, so that dismissing something does not work the whole reading out again.
  const excludedKeys = choices.excluded.map(([key]) => key).join('\n');
  const excluded = useMemo(() => excludedKeys.split('\n').filter(Boolean), [excludedKeys]);
  const found = useMemo(() => findThemes(loaded, { day, excluded }), [loaded, day, excluded]);
  const held = useMemo(
    () => findGaps(loaded, { day, excluded, ...(checklists ? { checklists } : {}) }),
    [loaded, day, excluded, checklists],
  );

  const [last, setLast] = useState<Notice>();
  // Taken back in another tab, or overtaken by a new reading, it says nothing any more.
  const notice = last && stillHolds(last, choices, found.themes, held.gaps) ? last : undefined;
  const undo = useRef<HTMLButtonElement>(null);
  useLayoutEffect(keepFocus);
  // After a press the focus goes on from the heading to Undo.
  useEffect(() => {
    if (last) undo.current?.focus();
  }, [last]);
  const hide = (change: (choices: Choices) => Choices, done: Notice) => {
    update(change);
    setLast(done);
  };
  const show = (change: (choices: Choices) => Choices) => {
    update(change);
    setLast(undefined);
  };

  const themes = found.themes.filter((theme) => !isThemeDismissed(choices, theme));
  const gaps = held.gaps.filter((gap) => !isGapDismissed(choices, gap));
  const hidden: Array<{ key: string; text: string; back: (choices: Choices) => Choices }> = [
    ...choices.excluded.map(([key, label]) => ({
      key: `topic\n${key}`,
      text: `Excluded topic: ${label}`,
      back: (c: Choices) => includeTopic(c, key),
    })),
    ...found.themes
      .filter((theme) => !themes.includes(theme))
      .map((theme) => ({
        key: `theme\n${theme.key}`,
        text: `Dismissed topic: ${theme.label}`,
        back: (c: Choices) => restoreTheme(c, theme),
      })),
    ...held.gaps
      .filter((gap) => !gaps.includes(gap))
      .map((gap) => ({
        key: `gap\n${gap.expectation.key}`,
        text: `Dismissed gap: ${gap.expectation.text}`,
        back: (c: Choices) => restoreGap(c, gap),
      })),
  ];
  const partial = isPartial(loaded);
  const asked = held.gaps.length + held.covered.length + held.unchecked.length + held.excluded;

  return (
    <section aria-labelledby={`${id}-title`} className="min-w-0">
      <h2 id={`${id}-title`} tabIndex={-1} className="text-lg text-fg">
        Themes and gaps
      </h2>
      <p className="mt-1 text-md text-fg-muted">
        What {scopeName(loaded.scope)} keeps coming back to, and where its evidence is thin for what
        it asks. From {count(found.read, 'different line')} of {count(loaded.notes.length, 'note')}.
      </p>
      {partial ? (
        <p className="mt-3 rounded-md border border-warning bg-warning-soft px-3 py-2 text-md text-fg">
          Not every note was read to its end, so topics and evidence may be missing here.
        </p>
      ) : null}
      <div className="mt-3 flex flex-wrap items-center gap-2">
        <p role="status" className="text-md text-fg">
          {notice?.text}
        </p>
        {notice ? (
          <Button
            ref={undo}
            onClick={() => {
              show(notice.undo);
            }}
          >
            Undo
          </Button>
        ) : null}
      </div>

      <h3 id={`${id}-themes`} className="mt-4 mb-3 text-md font-medium text-fg">
        Topics that keep coming back
      </h3>
      {themes.length > 0 ? (
        <Cards
          label="Topics that keep coming back"
          items={themes}
          card={(theme, i) => (
            <li key={theme.key}>
              <ThemeCard
                theme={theme}
                headingId={`${id}-theme-${String(i)}`}
                onDismiss={() => {
                  hide((c) => dismissTheme(c, theme), {
                    text: `Dismissed “${theme.label}” until a later day brings something new about it.`,
                    undo: (c) => restoreTheme(c, theme),
                    dismissed: theme,
                  });
                }}
                onExclude={() => {
                  hide((c) => excludeTopic(c, theme), {
                    text: `Excluded “${theme.label}”. Lines that have it are left out.`,
                    undo: (c) => includeTopic(c, theme.key),
                    excluded: theme,
                  });
                }}
              />
            </li>
          )}
        />
      ) : (
        <p className="text-md text-fg-muted">
          {found.themes.length > 0
            ? 'You dismissed every topic found.'
            : `No topic${partial ? ' in what was read' : ''} is on ${String(MIN_DAYS)} separate days with a source of its own on each. The lines are from ${count(found.days, 'day')}.`}
        </p>
      )}
      {found.undated > 0 ? (
        <p className="mt-2 text-sm text-fg-muted">
          {count(found.undated, 'line')} {found.undated === 1 ? 'names' : 'name'} no day and{' '}
          {found.undated === 1 ? 'is' : 'are'} not counted.
        </p>
      ) : null}
      {found.common.length > 0 ? (
        <p className="mt-2 text-sm text-fg-muted">
          Left out, because more than half of the lines have them: {found.common.join(', ')}.
        </p>
      ) : null}
      {found.repeats.length > 0 ? (
        <details className="mt-2">
          <summary className="cursor-pointer text-sm text-fg">
            {count(found.repeats.length, 'line')} written again and again, counted once
          </summary>
          <ul className="mt-2 flex flex-col gap-2">
            {found.repeats.map(({ example, lines, first, last }) => (
              <li key={`${example.note}\n${example.line}`}>
                <LineLink line={example}>
                  . {count(lines, 'line')} like it
                  {first !== undefined && last !== undefined && first !== last
                    ? `, from ${first} to ${last}`
                    : ''}
                  .
                </LineLink>
              </li>
            ))}
          </ul>
        </details>
      ) : null}

      <h3 className="mt-6 mb-3 text-md font-medium text-fg">Evidence for what this project asks</h3>
      {asked === 0 ? (
        <p className="text-md text-fg-muted">
          {partial ? 'In what was read there is' : 'There is'} no goal and no open question, and no
          checklist was given. So there is nothing to hold the evidence against.
        </p>
      ) : null}
      {VERDICTS.map(({ verdict, title }) => {
        const items = gaps.filter((gap) => gap.verdict === verdict);
        return items.length === 0 ? null : (
          <div key={verdict} className="mb-4">
            <h4 className="mb-2 text-md text-fg">
              {title} <span className="text-fg-muted tabular-nums">{String(items.length)}</span>
            </h4>
            <Cards
              label={title}
              items={items}
              card={(gap, i) => (
                <li key={gap.expectation.key}>
                  <GapCard
                    gap={gap}
                    headingId={`${id}-${verdict}-${String(i)}`}
                    partial={partial}
                    onDismiss={() => {
                      hide((c) => dismissGap(c, gap), {
                        text: 'Dismissed the gap. It comes back if the finding changes.',
                        undo: (c) => restoreGap(c, gap),
                        gap,
                      });
                    }}
                  />
                </li>
              )}
            />
          </div>
        );
      })}
      {held.excluded > 0 ? (
        <p className="mb-2 text-sm text-fg-muted">
          {count(held.excluded, 'goal, question or item', 'goals, questions or items')} left out: a
          topic you excluded is in {held.excluded === 1 ? 'it' : 'them'}.
        </p>
      ) : null}
      {held.gaps.length > 0 && gaps.length === 0 ? (
        <p className="text-md text-fg-muted">You dismissed every gap found.</p>
      ) : null}
      <Expectations
        title={`${count(held.covered.length, 'goal, question or item', 'goals, questions or items')} with enough separate sources`}
        about="Lines from enough separate sources have their words, or point at them. That does not say they are answered."
        items={held.covered}
      />
      <Expectations
        title={`${count(held.unchecked.length, 'goal, question or item', 'goals, questions or items')} not checked`}
        about="They have no word to look for, and no line points at them."
        items={held.unchecked}
      />

      {hidden.length > 0 ? (
        <details className="mt-4">
          <summary className="cursor-pointer text-md text-fg">
            Dismissed and excluded{' '}
            <span className="text-fg-muted tabular-nums">{String(hidden.length)}</span>
          </summary>
          <p className="mt-2 text-sm text-fg-muted">Kept in this browser only.</p>
          <ul className="mt-2 flex flex-col gap-2">
            {hidden.map(({ key, text, back }) => (
              <li key={key} className="flex flex-wrap items-center gap-2 text-md text-fg">
                <span className="min-w-0 break-words">{text}</span>
                <Button
                  aria-label={`Show again. ${text}`}
                  onClick={() => {
                    show(back);
                  }}
                >
                  Show again
                </Button>
              </li>
            ))}
          </ul>
        </details>
      ) : null}
      <Method />
    </section>
  );
}

function Expectations({
  title,
  about,
  items,
}: {
  title: string;
  about: string;
  items: readonly Expectation[];
}) {
  if (items.length === 0) return null;
  return (
    <details className="mt-2">
      <summary className="cursor-pointer text-md text-fg">{title}</summary>
      <p className="mt-2 text-sm text-fg-muted">{about}</p>
      <ul className="mt-2 flex flex-col gap-2 text-md text-fg">
        {items.map(({ key, text, from }) => (
          <li key={key} className="min-w-0 break-words">
            {'line' in from ? (
              <Link to={evidenceHref(from)} className={LINK}>
                <LineText text={text} />
              </Link>
            ) : (
              text
            )}
          </li>
        ))}
      </ul>
    </details>
  );
}
