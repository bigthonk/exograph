// The cards: changes of position as before and after, predictions beside their outcomes,
// the predictions whose outcome is not known, and the replacements that show no change of
// position. Plain text and links in reading order: nothing opens, moves or loads, so the
// keyboard reaches all of it and there is no motion to reduce. It asks the server nothing
// and keeps nothing: it shows the lines it is given.

import { useId, type ReactNode } from 'react';
import { Link } from 'react-router';

import { HOME, atlasSearch } from '../../atlas/url';
import { plainText } from '../../compose/plain';
import {
  AuthorChip,
  Fact,
  Facts,
  LINK,
  LineText,
  ProvenanceChip,
  codeReaderHref,
  describeAnchor,
  identityName,
  inspectHref,
  inspectLineHref,
  parseLine,
} from '../../provenance';
import { isNamed, locatorText, rangeText as periodText } from '../../provenance/plain';
import { compareValue, dayCount, daysBetween, rangeText, recording, span } from '../model';
import { conditionsOf } from './model';
import type {
  Aside,
  AsideWhy,
  ChangeCard,
  Dispute,
  Entry,
  OpenPrediction,
  Outcome,
  Period,
  PredictionCard,
  Reflections,
  Verdict,
  Withheld,
  WithheldWhy,
} from './model';

const CARD = 'flex min-w-0 flex-col gap-4 rounded-lg border border-line bg-surface p-4 shadow-sm';
const SIDE = 'flex min-w-0 flex-col gap-3 rounded-md border border-line bg-surface p-3';
const LABEL = 'text-xs text-fg-subtle uppercase';

/** How a line's writer marked it, by its provenance tag. */
const MARKED: Record<'stated' | 'inferred' | 'hunch' | 'none', string> = {
  stated: 'marked it as stated',
  inferred: 'marked it as inferred',
  hunch: 'marked it as a hunch',
  none: 'did not say how it is known',
};

// ---- one line ----

/** What a line says; a replacement without the pointer at what it replaced. */
function wordsOf(entry: Entry): string | undefined {
  return entry.raw === undefined ? undefined : plainText(entry.raw);
}

/** A pair of lines for a name: two cards can share the earlier one. */
function pairText(before: Entry, after: Entry): string {
  return `${spoken(before)}, then ${spoken(after)}`;
}

/** The words for a control's name: a link as its title, not as `[[Title#^id]]`. */
function spoken(entry: Entry): string {
  return (wordsOf(entry) ?? `a line of ${entry.title}`).replace(
    /\[\[([^\]|#]*)(?:#[^\]|]*)?(?:\|([^\]]*))?\]\]/g,
    (_, title: string, alias: string | undefined) => alias ?? title,
  );
}

function Unknown({ children }: { children: ReactNode }) {
  return <span className="text-fg-muted italic">{children}</span>;
}

function Words({ entry }: { entry: Entry }) {
  const words = wordsOf(entry);
  return words === undefined ? (
    <Unknown>The text of this line was not read.</Unknown>
  ) : (
    <LineText text={words} />
  );
}

function LineLink({ entry }: { entry: Entry }) {
  return (
    <Link className={LINK} to={inspectLineHref(entry.line.loc)}>
      Open in the Inspector<span className="sr-only">: {spoken(entry)}</span>
    </Link>
  );
}

/** What a line cites, each source under the name the line gives it. */
function Cites({ entry: { line, support } }: { entry: Entry }) {
  const { sources, anchors, unsourced } = line;
  return (
    <>
      {sources.length + anchors.length > 0 ? (
        <ul className="flex flex-col gap-1">
          {sources.map((source, i) => (
            <li key={`s${String(i)}`}>
              {source.resolved ? (
                <Link
                  className={LINK}
                  to={inspectHref({ vault: line.loc.vault, note: source.target })}
                >
                  {source.target}
                </Link>
              ) : (
                <>
                  {source.target}{' '}
                  <span className="font-medium text-warning">Source unavailable</span>
                </>
              )}
              {source.at ? <span className="text-fg-muted">, {locatorText(source.at)}</span> : null}
            </li>
          ))}
          {anchors.map((anchor, i) => (
            <li key={`a${String(i)}`}>
              <Link className={`${LINK} break-all`} to={codeReaderHref(anchor.anchor)}>
                {describeAnchor(anchor.anchor)?.place ?? anchor.anchor}
              </Link>
              {anchor.drift === 'unresolved' ? (
                <>
                  {' '}
                  <span className="font-medium text-warning">Code unavailable</span>
                </>
              ) : null}
            </li>
          ))}
        </ul>
      ) : null}
      {unsourced !== undefined ? (
        <p>
          <span className="text-fg-muted">Marked as the owner’s own call: </span>
          {unsourced}
        </p>
      ) : null}
      {support === 'none' ? <Unknown>No source and no code</Unknown> : null}
      {support === 'cut' ? (
        <Unknown>Not all known: the server cut some details of this line</Unknown>
      ) : null}
    </>
  );
}

/** The range a line applies in, and whether the line itself names it. */
function Effective({ entry }: { entry: Entry }) {
  const range = rangeText(entry.dates);
  if (range === null) return <Unknown>Unknown: no effective date and no observation date</Unknown>;
  const counted = entry.raw !== undefined && parseLine(entry.raw).effective === undefined;
  return (
    <>
      {range}
      {counted ? ' (counted from the observation date: it names no effective date)' : null}
    </>
  );
}

function Forecast({ period }: { period: Period }) {
  if (period === 'unread') return <Unknown>Unknown: the text of the line was not read</Unknown>;
  if (period === 'none') return <Unknown>None: it names no day by which to judge it</Unknown>;
  return <>{periodText(period)}</>;
}

/** One line: its words, who wrote it, its three dates and what it cites. */
function Line({
  entry,
  label,
  period,
  measurement = false,
  children,
}: {
  entry: Entry;
  label: string;
  /** Given for a prediction: its range is what it is about, not when it applies. */
  period?: Period;
  measurement?: boolean;
  children?: ReactNode;
}) {
  const { line } = entry;
  const conditions = measurement || period !== undefined ? conditionsOf(entry) : undefined;
  return (
    <div className={SIDE}>
      <h4 className={LABEL}>{label}</h4>
      <p className="min-w-0 text-md text-fg">
        <Words entry={entry} />
      </p>
      {entry.shortened ? (
        <p className="text-sm text-warning">
          The server shortened this line, so a qualification may be missing. Open it to read all of
          it.
        </p>
      ) : null}
      <div className="flex min-w-0 flex-wrap items-center gap-1">
        <AuthorChip author={line.author} />
        <ProvenanceChip provenance={line.provenance} />
      </div>
      {line.author.origin === 'implicit' && isNamed(line.author) ? (
        <p className="text-sm text-fg-muted">
          The name comes from the text of the note; no author record backs it.
        </p>
      ) : null}
      <Facts>
        {conditions && (
          <>
            <Fact term="Operation">{conditions.operation ?? <Unknown>Unknown</Unknown>}</Fact>
            <Fact term="Scope">{conditions.scope ?? <Unknown>Unknown</Unknown>}</Fact>
            <Fact term="Revision">{conditions.revision ?? <Unknown>Unknown</Unknown>}</Fact>
          </>
        )}
        {period === undefined ? (
          <Fact term="Effective">
            <Effective entry={entry} />
          </Fact>
        ) : (
          <Fact term="Period named">
            <Forecast period={period} />
          </Fact>
        )}
        <Fact term="Observed">
          {line.date ?? <Unknown>Unknown: no observation date on the line</Unknown>}
        </Fact>
        <Fact term="Known">
          {line.written ? (
            `written down ${line.written}, by its stamp`
          ) : (
            <Unknown>Unknown: the line has no stamp</Unknown>
          )}
        </Fact>
        <Fact term="Cites">
          <Cites entry={entry} />
        </Fact>
      </Facts>
      {children}
      <p className="text-sm text-fg-muted">
        {entry.title} · {line.loc.vault} · <LineLink entry={entry} />
      </p>
    </div>
  );
}

const AGAINST: Record<Dispute['against'], string> = {
  before: 'the earlier line. Nothing on record says whether the later line settles it',
  after: 'the later line',
  prediction: 'the prediction',
  outcome: 'the outcome',
  'earlier-outcome':
    'an earlier outcome that was replaced. Nothing on record says whether the replacement settles it',
};

function Disputes({ disputes }: { disputes: readonly Dispute[] }) {
  return disputes.map(({ entry, against }) => (
    <Line key={`${entry.key}\n${against}`} entry={entry} label="Still disputed">
      <p className="text-sm text-fg">
        This line contradicts {AGAINST[against]}.
        {entry.standing.state === 'replaced'
          ? ' The line that replaces it is not a stated one with evidence, or was not read, so it settles nothing here.'
          : null}
      </p>
    </Line>
  ));
}

function Notes({ notes }: { notes: readonly (string | null | false)[] }) {
  const said = notes.filter((n): n is string => typeof n === 'string');
  if (said.length === 0) return null;
  return (
    <ul className="flex list-disc flex-col gap-1 pl-5 text-md text-fg">
      {said.map((text) => (
        <li key={text}>{text}</li>
      ))}
    </ul>
  );
}

function Card({
  title,
  about,
  children,
}: {
  title: string;
  /** What the card is about, in words: it tells cards of one title apart by name. */
  about: string;
  children: ReactNode;
}) {
  const heading = useId();
  return (
    <li>
      <article aria-labelledby={heading} className={CARD}>
        <h3 id={heading} className="text-lg text-fg">
          {title}
          <span className="sr-only">: {about}</span>
        </h3>
        {children}
      </article>
    </li>
  );
}

const PAIR = 'grid min-w-0 gap-3 md:grid-cols-2';

/** The sources that are out of reach, in a sentence. */
function missingText({ missing }: Entry, what: string): string | null {
  const last = missing.at(-1);
  if (last === undefined) return null;
  const one = missing.length === 1;
  const names = one ? last : `${missing.slice(0, -1).join(', ')} and ${last}`;
  return `${what} cites ${names}, which ${one ? 'is' : 'are'} not in the vault for you to read, so ${one ? 'that part' : 'those parts'} of its evidence cannot be checked.`;
}

/** How a line stands today. The Inspector's own words name a section that is not here. */
function standingText({ standing }: Entry): string {
  return standing.text.replace(': see Replacement.', '.');
}

// ---- a change of position ----

function changeTitle({ claim, before, after }: ChangeCard, viewer: string | undefined): string {
  const nameOf = ({ line }: Entry) =>
    line.author.actor === viewer ? 'you' : identityName(line.author.actor);
  const [first, then] = [nameOf(before), nameOf(after)];
  const start = then === 'you' ? 'You' : then;
  switch (claim) {
    case 'person':
      return `${start} revised what ${first === 'you' ? 'you' : 'they'} stated`;
    case 'people':
      return `${start} replaced what ${first} stated`;
    case 'record':
      return 'The recorded position changed';
  }
}

function claimText({ claim, before }: ChangeCard, viewer: string | undefined): string | null {
  switch (claim) {
    case 'person':
      return null;
    case 'people': {
      const { actor } = before.line.author;
      return actor === viewer
        ? 'This does not show that you changed your mind.'
        : `This does not show that ${identityName(actor)} changed their mind.`;
    }
    case 'record':
      return 'At least one of these lines is not on record as a person’s own statement, so this does not show whose mind changed.';
  }
}

function lateText({ dates }: Entry): string | null {
  const fact = recording(dates);
  if (fact.kind !== 'late') return null;
  const gap = fact.days === undefined ? 'later' : `${dayCount(fact.days)} later`;
  return `Late evidence: the later line holds from ${fact.from} and was written down on ${fact.written}, ${gap}.`;
}

function rivalsText(count: number): string | null {
  if (count === 0) return null;
  const others = count === 1 ? 'Another line replaces' : `${String(count)} other lines replace`;
  return `${others} the earlier one too. This card does not work out which of them stands.`;
}

function Change({ card, viewer }: { card: ChangeCard; viewer: string | undefined }) {
  const { before, after } = card;
  const pair = pairText(before, after);
  const { vault, note, line_id: id } = before.line.loc;
  const compare = `/atlas${atlasSearch({
    ...HOME,
    vault,
    folder: note.includes('/') ? note.slice(0, note.indexOf('/')) : null,
    note,
    line: id ?? null,
    compare: compareValue({ before, after: card.afterLoc }),
  })}`;
  return (
    <Card title={changeTitle(card, viewer)} about={pair}>
      <div className={PAIR}>
        <Line entry={before} label="Before" />
        <Line entry={after} label="After" />
      </div>
      <Notes
        notes={[
          claimText(card, viewer),
          lateText(after),
          after.standing.state === 'current' ? null : `The later line: ${standingText(after)}`,
          rivalsText(card.rivals),
          missingText(before, 'The earlier line'),
          missingText(after, 'The later line'),
        ]}
      />
      <Disputes disputes={card.disputes} />
      <p>
        <Link className={LINK} to={compare}>
          Compare their dates on the Atlas<span className="sr-only">: {pair}</span>
        </Link>
      </p>
    </Card>
  );
}

// ---- a prediction and its outcome ----

const VERDICT: Record<Verdict, string> = {
  fulfilled: 'recorded as fulfilled',
  partly: 'recorded as partly fulfilled',
  not: 'recorded as not fulfilled',
  unclear: 'outcome recorded as unclear',
};

function resultText({ result, disputes }: PredictionCard): string {
  const said =
    result === null
      ? 'an outcome is recorded, without a verdict'
      : result === 'disagree'
        ? 'the recorded outcomes disagree'
        : VERDICT[result];
  // An objection to an outcome since replaced is no objection to the verdict shown.
  const disputed = disputes.some((d) => d.against !== 'earlier-outcome');
  return `Prediction: ${said}${disputed ? ' (disputed)' : ''}`;
}

/** An outcome written down on a later day than it was observed. */
function learnedText({ entry: { line } }: Outcome): string | null {
  const [seen, stamp] = [span(line.date), span(line.written)];
  if (!seen || !stamp || stamp.first <= seen.last) return null;
  const days = daysBetween(line.date, line.written);
  return `It was written down ${days === undefined ? 'later than' : `${dayCount(days)} after`} it was observed.`;
}

function earlyText(period: Period): string {
  const open = typeof period !== 'string' && period.to === undefined;
  return `It is dated before the period that the prediction names ${open ? 'had started' : 'was over'}.`;
}

function OutcomeLine({ outcome, period }: { outcome: Outcome; period: Period }) {
  const { entry, verdict } = outcome;
  return (
    <Line entry={entry} label="Outcome" measurement>
      <Notes
        notes={[
          verdict === null &&
            !entry.shortened &&
            'It gives no verdict: read it beside the prediction.',
          entry.shortened && 'Its verdict cannot be checked from the shortened line.',
          learnedText(outcome),
          outcome.early && earlyText(period),
          outcome.orderUnclear &&
            'The dates do not show that the prediction was made before this outcome.',
          outcome.hindsight &&
            'The prediction was written down only after this outcome, so its stamp does not show that it was made before.',
          ['ended', 'later'].includes(entry.standing.state) && `This line: ${standingText(entry)}`,
          missingText(entry, 'This line'),
        ]}
      />
    </Line>
  );
}

const ASIDE: Record<Exclude<AsideWhy, 'not-stated' | object>, string> = {
  unsupported: 'nothing it is known to cite can be opened',
  undated: 'it has no date',
  future: 'its date is still to come',
  'recorded-later': 'it was written down after the cutoff',
  'recording-unknown': 'its stamp does not show that it was written down by the cutoff',
  'conditions-unknown': 'some measurement conditions are unknown',
  before: 'it is dated before the prediction was made',
  'no-order': 'the prediction has no date to hold it against',
  replaced: 'it was replaced, and no line that was read stands in its place',
};

function Asides({ aside }: { aside: readonly Aside[] }) {
  return aside.map(({ entry, why }) => (
    <Line key={entry.key} entry={entry} label="Not counted as an outcome" measurement>
      <p className="text-sm text-fg">
        Not counted:{' '}
        {why === 'not-stated'
          ? `its writer ${MARKED[entry.line.provenance ?? 'none']}`
          : typeof why === 'object'
            ? `different ${why.different.join(', ')}`
            : ASIDE[why]}
        .
        {typeof why === 'object' && entry.line.provenance !== 'stated'
          ? ` Its writer ${MARKED[entry.line.provenance ?? 'none']}.`
          : null}
      </p>
    </Line>
  ));
}

const UNREAD =
  'A line that replaces a recorded outcome was not read, so something else may stand now.';

function vagueText(period: Period): string | null {
  return period === 'none'
    ? 'The prediction names no period, so when to judge it is a matter of reading.'
    : null;
}

/** A replaced prediction still has its outcome, and says that it was replaced. */
function revisedText(entry: Entry): string | null {
  return entry.standing.state === 'replaced' ? `The prediction: ${standingText(entry)}` : null;
}

function Prediction({ card }: { card: PredictionCard }) {
  const { prediction, period } = card;
  const verdicts = card.result !== null && card.result !== 'disagree';
  return (
    <Card title={resultText(card)} about={spoken(prediction)}>
      <div className={PAIR}>
        <Line entry={prediction} label="Prediction" period={period} />
        {card.outcomes.map((outcome) => (
          <OutcomeLine key={outcome.entry.key} outcome={outcome} period={period} />
        ))}
      </div>
      <Notes
        notes={[
          card.unread && UNREAD,
          verdicts && 'The verdict is the one the outcome line gives. Nothing here judges it.',
          vagueText(period),
          revisedText(prediction),
          missingText(prediction, 'The prediction'),
        ]}
      />
      <Asides aside={card.aside} />
      <Disputes disputes={card.disputes} />
    </Card>
  );
}

function whyOpen({ why, period }: OpenPrediction, today: string): string {
  if (why === 'undated') {
    return 'Nothing on the line says when it was made, so no outcome can be held against it.';
  }
  if (why === 'none-qualifies') return 'An outcome was recorded, and none that can be counted.';
  const none = 'No outcome is among the lines read';
  if (typeof period === 'string') return `${none}.`;
  const from = span(period.from)?.first ?? period.from;
  if (from > today) return `${none}: its period starts on ${period.from}.`;
  const to = span(period.to)?.first;
  if (to === undefined) return `${none}. Its period started on ${period.from}.`;
  return to > today
    ? `${none}: its period lasts until ${period.to ?? ''}.`
    : `${none}, though its period ended on ${period.to ?? ''}.`;
}

function Open({ card, today }: { card: OpenPrediction; today: string }) {
  const { prediction, period } = card;
  return (
    <Card title="Prediction: outcome not known" about={spoken(prediction)}>
      <Line entry={prediction} label="Prediction" period={period} />
      <Notes
        notes={[
          whyOpen(card, today),
          card.unread && UNREAD,
          vagueText(period),
          revisedText(prediction),
          missingText(prediction, 'The prediction'),
        ]}
      />
      <Asides aside={card.aside} />
      <Disputes disputes={card.disputes} />
    </Card>
  );
}

// ---- what is not shown as a change of position ----

function withheldText({ why, after }: { why: WithheldWhy; after: Entry | undefined }): string {
  switch (why) {
    case 'after-not-stated': {
      const who =
        after?.line.author.kind === 'ai'
          ? 'An agent wrote the later line and'
          : 'The writer of the later line';
      return `${who} ${MARKED[after?.line.provenance ?? 'none']}. That does not show that anybody changed their mind.`;
    }
    case 'before-not-stated':
      return 'The earlier line was not stated by anyone, so replacing it changes no stated position.';
    case 'same-words':
      return 'Both lines say the same: only their dates, author or evidence differ.';
    case 'after-unsupported':
      return 'Nothing the later line is known to cite can be opened.';
    case 'before-unsupported':
      return 'Nothing the earlier line is known to cite can be opened.';
    case 'unread':
      return 'A line that replaces it was not read.';
  }
}

function WithheldChange({ item }: { item: Withheld }) {
  const { before, after } = item;
  return (
    <Card
      title="Replaced, with no change of position shown"
      about={after ? pairText(before, after) : spoken(before)}
    >
      <div className={PAIR}>
        <Line entry={before} label="Before" />
        {after ? <Line entry={after} label="After" /> : null}
      </div>
      <Notes notes={[withheldText(item)]} />
      <Disputes disputes={item.disputes} />
    </Card>
  );
}

// ---- the whole ----

function Section({ title, children }: { title: string; children: ReactNode }) {
  const heading = useId();
  return (
    <section aria-labelledby={heading} className="flex flex-col gap-3">
      <h2 id={heading} className="text-xl text-fg">
        {title}
      </h2>
      <ul className="flex flex-col gap-4">{children}</ul>
    </section>
  );
}

export interface ReflectionCardsProps {
  reflections: Reflections;
  /** The signed-in identity (`Session.caller.actor`), to say "you" of its own lines. */
  viewer?: string;
}

/** The cards of `reflections`, under level 2 headings: the page around them has the h1. */
export function ReflectionCards({ reflections, viewer }: ReflectionCardsProps) {
  const { changes, predictions, open, withheld, unlinked, incomplete, today } = reflections;
  const none = changes.length + predictions.length + open.length + withheld.length === 0;
  return (
    <div className="flex flex-col gap-8">
      {incomplete.length > 0 ? (
        <p className="text-md text-warning">
          Not read whole: {incomplete.join(', ')}. A change, an objection or an outcome can be
          missing here.
        </p>
      ) : null}
      {none ? (
        <p className="text-md text-fg-muted">
          The lines read hold no replaced position and no prediction.
        </p>
      ) : null}
      {changes.length > 0 ? (
        <Section title="Changes of position">
          {changes.map((card) => (
            <Change key={card.key} card={card} viewer={viewer} />
          ))}
        </Section>
      ) : null}
      {predictions.length + open.length > 0 ? (
        <p className="text-md text-fg-muted">Outcome recording cutoff: {today} (inclusive).</p>
      ) : null}
      {predictions.length > 0 ? (
        <Section title="Predictions and outcomes">
          {predictions.map((card) => (
            <Prediction key={card.key} card={card} />
          ))}
        </Section>
      ) : null}
      {open.length > 0 ? (
        <Section title="Outcome not known">
          {open.map((card) => (
            <Open key={card.key} card={card} today={today} />
          ))}
        </Section>
      ) : null}
      {withheld.length > 0 ? (
        <Section title="Not shown as a change of position">
          {withheld.map((item) => (
            <WithheldChange key={item.key} item={item} />
          ))}
        </Section>
      ) : null}
      {unlinked.length > 0 ? (
        <div className="text-md text-fg-muted">
          <p>These outcome lines name no prediction among the lines read:</p>
          <ul className="flex list-disc flex-col gap-1 pl-5">
            {unlinked.map((entry) => (
              <li key={entry.key}>
                <Words entry={entry} /> · <LineLink entry={entry} />
              </li>
            ))}
          </ul>
        </div>
      ) : null}
    </div>
  );
}
