// From a private recap to a file for others, one deliberate step at a time: choose, make,
// look, save. The notes are listed again and held against what was approved before the file
// is made and once more before it is saved. A look that fails, or shows anything else,
// throws the file away. A separate text handoff can copy selected observations to the
// clipboard. None of them are passed to the public picture renderers.

import { useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from 'react';

import type { Session } from '../../api/generated';
import { rulesOf, type Exclusions, type Rules } from '../../briefing/rediscovery/exclusions';
import { Button } from '../../components/Button';
import { useTheme } from '../../theme/theme-context';
import type { StillReason } from '../movie';
import { LookForm, PeriodFacts, Selection, Transformation, type SharePeriod } from './Choose';
import { makeFile, modelsFor, saveFile, type Look, type PublicFile } from './file';
import { Handoff } from './Handoff';
import { Preview } from './Preview';
import type { ReadShare } from './read';
import {
  accessKey,
  approvalKey,
  isWhole,
  publicModels,
  vaultRows,
  type ShareReading,
} from './selection';

export interface SharePanelProps {
  /** The session the page shows. Another viewer or another reach starts the panel anew. */
  session: Session;
  period: SharePeriod;
  /** Lists the notes at both ends, afresh each time: `shareReader`. */
  read: ReadShare;
  /** What the viewer never wants counted, for every vault. */
  exclusions?: Exclusions | undefined;
  /** Hears each session the server answers with, also when nothing else could be read. */
  onSession?: (session: Session) => void;
  /** Back to the recap. Nothing is kept. */
  onClose: () => void;
}

const NOTICES = {
  none: '',
  restarted:
    'Your access, the project, the period or your exclusions changed, so this starts again.',
  changed:
    'Your notes or your access changed, so nothing was kept. Look at what counts now, then make the preview again.',
  cancelled: 'Cancelled. Nothing was kept.',
  discarded: 'The preview is gone. Nothing was saved from it.',
  broken: 'The file could not be made here. Nothing was kept.',
} as const;
type Notice = keyof typeof NOTICES;

const REASONS: Record<StillReason, string> = {
  'asked-for': 'You asked for the closing picture.',
  'no-encoder': 'This browser cannot make a video, so the file is the movie’s closing picture.',
  'low-memory': 'This device has little memory, so the file is the movie’s closing picture.',
  'encoder-failed':
    'The browser stopped making the video, so the file is the movie’s closing picture.',
  'too-large': 'The video would be too large, so the file is the movie’s closing picture.',
};

type Step =
  | { at: 'reading' }
  | { at: 'unread' }
  | { at: 'choosing'; reading: ShareReading }
  | { at: 'handoff'; reading: ShareReading }
  /** `part` of the movie is done; null while access is checked, or a picture is drawn. */
  | { at: 'making'; reading: ShareReading; part: number | null }
  | {
      at: 'preview';
      reading: ShareReading;
      file: PublicFile;
      approval: string;
      /** The file is on the page. Until then it cannot be saved. */
      seen: boolean;
      saving: 'no' | 'checking' | 'handed-over';
    };

/** Asked after each wait: whoever stopped the work has already said what comes next. */
const stopped = (signal: AbortSignal) => signal.aborted;

export function SharePanel({ exclusions, ...props }: SharePanelProps) {
  const { session, period } = props;
  const rules = useMemo(() => rulesOf(exclusions ?? {}), [exclusions]);
  const key = JSON.stringify([accessKey(session), props.read.projects, period, rules.key]);
  // Each change makes a new panel, which stops and forgets whatever the last one held.
  const [seen, setSeen] = useState({ key, changes: 0 });
  if (seen.key !== key) setSeen({ key, changes: seen.changes + 1 });
  return (
    <Panel
      key={seen.changes}
      {...props}
      rules={rules}
      first={seen.changes === 0 ? 'none' : 'restarted'}
    />
  );
}

function Panel({
  session,
  period,
  read,
  rules,
  first,
  onSession,
  onClose,
}: Omit<SharePanelProps, 'exclusions'> & { rules: Rules; first: Notice }) {
  const id = useId();
  const { reducedMotion } = useTheme();
  const [step, setStep] = useState<Step>({ at: 'reading' });
  const [notice, setNotice] = useState<Notice>(first);
  const [ticked, setTicked] = useState<ReadonlySet<string>>(new Set());
  const [chosen, setChosen] = useState<Omit<Look, 'gentle'> & { gentle: boolean | null }>({
    kind: 'single',
    format: 'png',
    theme: 'light',
    gentle: null,
  });
  // The app's motion setting, until the person says otherwise for this movie.
  const look: Look = { ...chosen, gentle: chosen.gentle ?? reducedMotion };

  /** A vault that went away is no longer ticked, and is not ticked when it comes back. */
  const keepTicked = ({ vaults }: Session) => {
    setTicked((now) => new Set([...now].filter((vault) => vaults.read.includes(vault))));
  };

  // One piece of work at a time: a new one, a cancel or leaving the page stops the last.
  const work = useRef<AbortController | null>(null);
  const begin = () => {
    work.current?.abort();
    work.current = new AbortController();
    return work.current.signal;
  };

  /**
   * Lists again. Null when the server could not say, or answers for somebody else. When its
   * session is not that of `last`, what is on the page goes at once: the counts and the file
   * may be of a vault that is no longer the viewer's to see, whatever else is answered.
   */
  const lookAgain = async (signal: AbortSignal, last: ShareReading | null, handoffKey?: string) => {
    const hear = (now: Session) => {
      onSession?.(now);
      if (!last || accessKey(now) === accessKey(last.session)) return;
      keepTicked(now);
      setStep({ at: 'reading' });
    };
    try {
      return await read(
        { before: period.before, after: period.after },
        rules,
        session,
        signal,
        hear,
        handoffKey,
      );
    } catch {
      // Whatever it says may name a note or a vault: only that it failed is shown.
      return null;
    }
  };

  const start = async () => {
    const signal = begin();
    setStep({ at: 'reading' });
    const reading = await lookAgain(signal, null);
    if (stopped(signal)) return;
    setStep(reading ? { at: 'choosing', reading } : { at: 'unread' });
  };
  const opening = useRef(start);
  useLayoutEffect(() => {
    void opening.current();
    return () => work.current?.abort();
  }, []);

  /** Back to the form on what is there now. */
  const back = (reading: ShareReading | null, why: Notice) => {
    setNotice(why);
    if (!reading) {
      setStep({ at: 'unread' });
      return;
    }
    keepTicked(reading.session);
    setStep({ at: 'choosing', reading });
  };

  const make = async (approved: ShareReading) => {
    const signal = begin();
    const approval = approvalKey(approved, ticked);
    setNotice('none');
    setStep({ at: 'making', reading: approved, part: null });
    const reading = await lookAgain(signal, approved);
    if (stopped(signal)) return;
    if (!reading || approvalKey(reading, ticked) !== approval) {
      back(reading, 'changed');
      return;
    }
    let shown = 0;
    try {
      const file = await makeFile(publicModels(reading, ticked), look, signal, (part) => {
        // About one update for each percent is all that a page or a screen reader needs.
        if (stopped(signal) || part - shown < 0.01) return;
        shown = part;
        setStep({ at: 'making', reading, part });
      });
      if (stopped(signal)) return;
      setStep({ at: 'preview', reading, file, approval, seen: false, saving: 'no' });
    } catch {
      if (!stopped(signal)) back(reading, 'broken');
    }
  };

  /** A second press asks again and stops the first, so one file is saved. */
  const save = async (preview: Extract<Step, { at: 'preview' }>) => {
    const signal = begin();
    setStep({ ...preview, saving: 'checking' });
    const reading = await lookAgain(signal, preview.reading);
    if (stopped(signal)) return;
    if (!reading || approvalKey(reading, ticked) !== preview.approval) {
      back(reading, 'changed');
      return;
    }
    try {
      saveFile(preview.file);
    } catch {
      back(reading, 'broken');
      return;
    }
    setStep({ ...preview, saving: 'handed-over' });
  };

  const stop = (reading: ShareReading, why: Notice) => {
    work.current?.abort();
    back(reading, why);
  };

  // The control that was pressed goes away with its step: the focus goes to what took over.
  const heading = useRef<HTMLHeadingElement>(null);
  const previewHeading = useRef<HTMLHeadingElement>(null);
  const cancelButton = useRef<HTMLButtonElement>(null);
  const { at } = step;
  useEffect(() => {
    // Whoever is elsewhere on the page by now is left there.
    const { activeElement } = document;
    if (activeElement && activeElement !== document.body) return;
    const target = at === 'making' ? cancelButton : at === 'preview' ? previewHeading : heading;
    target.current?.focus();
  }, [at]);

  const reading = 'reading' in step ? step.reading : null;
  const rows = useMemo(() => (reading ? vaultRows(reading) : []), [reading]);
  // Asked only to say whether there would be something. No renderer sees this answer.
  const possible = useMemo(
    () => (reading ? modelsFor(look.kind, publicModels(reading, ticked)) : null),
    [reading, ticked, look.kind],
  );
  const whole = reading !== null && isWhole(reading);
  if (step.at === 'handoff') {
    return (
      <Handoff
        heading={heading}
        listing={step.reading.after}
        close={() => stop(step.reading, 'none')}
        readDraft={async (key) => {
          const signal = begin();
          const fresh = await lookAgain(signal, step.reading, key);
          if (signal.aborted) return;
          if (!fresh || !isWhole(fresh) || accessKey(fresh.session) !== accessKey(session)) {
            back(null, 'changed');
            return;
          }
          return fresh.draft;
        }}
      />
    );
  }

  const said =
    step.at === 'reading'
      ? 'Listing your notes at both ends of the period.'
      : step.at === 'making'
        ? step.part === null
          ? 'Checking your access, then drawing.'
          : 'Making the movie.'
        : step.at === 'preview' && step.saving === 'checking'
          ? 'Checking your notes and your access once more.'
          : step.at === 'preview' && step.saving === 'handed-over'
            ? `Handed to your browser to save as ${step.file.fileName}. Nothing was sent anywhere.`
            : NOTICES[notice];

  return (
    <section
      aria-labelledby={`${id}-title`}
      className="mx-auto flex max-w-3xl flex-col gap-5 rounded-lg border border-line bg-surface p-5 text-md text-fg"
    >
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 id={`${id}-title`} ref={heading} tabIndex={-1} className="text-2xl">
            Make a public picture
          </h2>
          <p className="mt-1 text-fg-muted">
            Made in this tab. Nothing is sent or shared, and nothing is saved until you press Save.
          </p>
        </div>
        <Button onClick={onClose}>Back to the recap</Button>
      </header>
      {/* One live region for the whole panel, there before its words are. */}
      <p role="status" className="sr-only">
        {said}
      </p>
      {notice !== 'none' && at !== 'reading' && <p className="font-medium">{NOTICES[notice]}</p>}
      {at === 'reading' && <p>{said}</p>}

      {at === 'unread' && (
        <div className="flex flex-col items-start gap-3">
          <p>
            Your notes and your access could not be checked, so nothing can be made. If your access
            changed, reload the page.
          </p>
          <Button onClick={() => void start()}>Try again</Button>
        </div>
      )}

      {step.at === 'choosing' && (
        <form
          className="flex flex-col gap-5"
          onSubmit={(event) => {
            event.preventDefault();
            if (possible) void make(step.reading);
          }}
        >
          <LookForm
            id={id}
            look={look}
            onChange={(change) => {
              setChosen((now) => ({ ...now, ...change }));
            }}
          />
          <PeriodFacts period={period} look={look} />
          <Selection
            rows={rows}
            ticked={ticked}
            kind={look.kind}
            rules={rules}
            onTick={(vault, on) => {
              const next = new Set(ticked);
              if (on) next.add(vault);
              else next.delete(vault);
              setTicked(next);
            }}
          />
          <Transformation />
          <div className="flex flex-wrap items-center gap-3">
            <Button
              type="submit"
              variant="primary"
              disabled={!possible}
              aria-describedby={`${id}-why`}
            >
              Approve these notes and make the preview
            </Button>
            {!whole && <Button onClick={() => void start()}>List them again</Button>}
          </div>
          <p id={`${id}-why`} className="text-fg-muted">
            {possible
              ? 'You see the file before anything can be saved.'
              : !whole
                ? 'Not every note could be listed, so nothing can be made.'
                : ticked.size === 0
                  ? 'Choose at least one vault first.'
                  : look.kind === 'single'
                    ? 'Nothing can be made of this: it takes a vault with at least ten notes that count.'
                    : 'Nothing can be made of this: both ends of the period take a vault with at least ten notes that count.'}
          </p>
          <div className="flex flex-col items-start gap-2 border-t border-line pt-4">
            <p>
              Need to share actual words and citations from a note? This is separate from the public
              picture.
            </p>
            <Button
              disabled={
                !whole ||
                session.cut ||
                session.caller.cut ||
                session.vaults.cut ||
                accessKey(step.reading.session) !== accessKey(session)
              }
              onClick={() => setStep({ at: 'handoff', reading: step.reading })}
            >
              Prepare a text copy
            </Button>
          </div>
        </form>
      )}

      {step.at === 'making' && (
        <div className="flex flex-wrap items-center gap-4">
          <p>{said}</p>
          {step.part !== null && (
            <progress aria-label="Making the movie" max={1} value={step.part} className="grow" />
          )}
          <Button
            ref={cancelButton}
            onClick={() => {
              stop(step.reading, 'cancelled');
            }}
          >
            Cancel
          </Button>
        </div>
      )}

      {step.at === 'preview' && (
        <>
          <section aria-labelledby={`${id}-preview`} className="flex flex-col gap-3">
            <h3
              id={`${id}-preview`}
              ref={previewHeading}
              tabIndex={-1}
              className="text-lg font-semibold"
            >
              This is all that others will see
            </h3>
            {step.file.still && <p>{REASONS[step.file.still]}</p>}
            <Preview
              file={step.file}
              onShown={() => {
                setStep((now) => (now.at === 'preview' ? { ...now, seen: true } : now));
              }}
              onBroken={() => {
                stop(step.reading, 'broken');
              }}
            />
            <p className="tabular-nums">
              {step.file.fileName} · {step.file.width} × {step.file.height} pixels ·{' '}
              {Math.ceil(step.file.blob.size / 1024)} KiB
            </p>
            <div>
              <h4 className="font-semibold">In words, for people who cannot see it</h4>
              <p>{step.file.words}</p>
            </div>
          </section>
          <p className="rounded-md bg-warning-soft px-4 py-3 text-warning">
            Look before you save. {possible?.after.warning} A copy you give away stays out there,
            also when your access ends.
          </p>
          <div className="flex flex-wrap gap-3">
            <Button variant="primary" disabled={!step.seen} onClick={() => void save(step)}>
              Save to this device
            </Button>
            <Button
              onClick={() => {
                stop(step.reading, 'discarded');
              }}
            >
              Discard the preview
            </Button>
          </div>
          {step.saving !== 'no' && <p className="text-fg-muted">{said}</p>}
          <section aria-label="What it was made from" className="flex flex-col gap-4 text-sm">
            <h3 className="font-semibold">What it was made from. Only you see this.</h3>
            <PeriodFacts period={period} look={look} />
            <Selection rows={rows} ticked={ticked} kind={look.kind} rules={rules} />
            <Transformation />
          </section>
        </>
      )}
    </section>
  );
}
