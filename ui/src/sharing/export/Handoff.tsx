import { useRef, useState, type Ref } from 'react';

import { Button } from '../../components/Button';
import { handoff, supportFor, type Draft } from './handoff-text';
import { isSource, isVisible, noteKey, type Listing } from './selection';

interface Props {
  heading: Ref<HTMLHeadingElement>;
  listing: Listing;
  readDraft: (key: string) => Promise<Draft | undefined>;
  close: () => void;
}

export function Handoff({ heading, listing, readDraft, close }: Props) {
  const finalHeading = useRef<HTMLHeadingElement>(null);
  const [key, setKey] = useState('');
  const [draft, setDraft] = useState<Draft>();
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const [omitted, setOmitted] = useState(new Set<string>());
  const [removed, setRemoved] = useState(new Set<number>());
  // Stage only observation choices. The note, evidence and attribution stay fixed during review.
  const [pending, setPending] = useState<Set<number>>();
  const [withholdReferences, setWithholdReferences] = useState(false);
  const [attribution, setAttribution] = useState(true);
  const incomplete = listing.unchecked.size > 0 || listing.notes.some((note) => note.cut);
  const choices = listing.notes.filter((note) => {
    const id = noteKey(note.vault, note.path);
    return (
      !note.cut &&
      isVisible(note) &&
      !isSource(note) &&
      !listing.excluded.has(id) &&
      !listing.unchecked.has(id)
    );
  });
  const affected = draft?.claims.flatMap((claim, index) => {
    const { qualification } = supportFor(claim, omitted);
    return qualification && !removed.has(index) ? [{ index, claim, qualification }] : [];
  });
  const excluded = pending ?? removed;
  const claims = draft?.claims.filter((_, i) => !excluded.has(i)) ?? [];
  const preview = draft && handoff({ ...draft, claims }, omitted, attribution);
  const citations = new Set(claims.flatMap((claim) => claim.citations));

  function clearDraft(retry: boolean) {
    setDraft(undefined);
    // A changed citation can have a new label. Never match old choices by position or name.
    setWithholdReferences(retry && (withholdReferences || omitted.size > 0));
    if (!retry) setAttribution(true);
    setOmitted(new Set());
    setRemoved(new Set());
    setPending(undefined);
  }

  function finishReview(changes?: Set<number>) {
    if (changes) setRemoved(changes);
    setPending(undefined);
    setMessage(changes ? 'Changes applied.' : 'Changes cancelled.');
    finalHeading.current?.focus();
  }

  async function check() {
    setBusy(true);
    setMessage('');
    const fresh = await readDraft(key);
    if (!fresh || (draft && JSON.stringify(draft) !== JSON.stringify(fresh))) {
      clearDraft(true);
      setMessage(
        draft
          ? 'The note changed or could not be checked. Nothing was copied. Start again.'
          : 'This note could not be checked for a preview. Try again or choose another note.',
      );
    } else if (!preview) {
      setDraft(fresh);
      if (withholdReferences) {
        setOmitted(new Set(fresh.claims.flatMap((claim) => claim.citations)));
        setMessage('Review the new observations. All references start unchecked.');
        setWithholdReferences(false);
      }
    } else {
      try {
        await navigator.clipboard.writeText(preview.text);
        setMessage('Handoff copied.');
      } catch {
        setMessage('The clipboard is unavailable. You can select the preview and copy it by hand.');
      }
    }
    setBusy(false);
  }

  return (
    <section
      aria-label="Text handoff"
      className="mx-auto flex w-full max-w-3xl flex-col gap-4 rounded-lg border border-line bg-surface p-5 text-md text-fg"
    >
      <h2 ref={heading} tabIndex={-1} className="text-2xl">
        Prepare a text handoff
      </h2>
      <p>
        This handoff contains private text. Choose one note for {listing.day}. Check the words
        themselves for names, paths and links. A copy grants no access and cannot be recalled.
      </p>
      <label className="flex min-w-0 flex-col gap-1">
        Project note
        <select
          className="w-full rounded-md border border-line-control bg-surface p-2"
          value={key}
          disabled={busy || !!pending}
          onChange={(event) => {
            setKey(event.target.value);
            clearDraft(false);
            setMessage('');
          }}
        >
          <option value="">Choose a note</option>
          {choices.map(({ vault, path }) => {
            const id = noteKey(vault, path);
            return (
              <option key={id} value={id}>
                {vault}/{path}
              </option>
            );
          })}
        </select>
      </label>
      {incomplete ? (
        <p>Some notes could not be checked and are unavailable.</p>
      ) : (
        !choices.length && <p>No eligible dated notes in this selection.</p>
      )}
      {draft && preview && (
        <>
          <fieldset hidden={!!pending} disabled={busy || !!pending} className="flex flex-col gap-2">
            <legend className="mb-2 font-semibold">Include in the copy</legend>
            {draft.claims.map((claim, index) => (
              <label key={index} className="wrap-anywhere">
                <input
                  type="checkbox"
                  checked={!excluded.has(index)}
                  onChange={(event) => {
                    const next = new Set(removed);
                    if (event.target.checked) next.delete(index);
                    else next.add(index);
                    setRemoved(next);
                    setMessage('');
                  }}
                />{' '}
                {claim.words}
                {!excluded.has(index) && (
                  <span className="block pl-5 text-sm text-fg-muted">
                    {supportFor(claim, omitted).summary}
                  </span>
                )}
              </label>
            ))}
            <label>
              <input
                type="checkbox"
                checked={attribution}
                onChange={(event) => {
                  setAttribution(event.target.checked);
                  setMessage('');
                }}
              />{' '}
              Attribution (writer names)
            </label>
            {[...citations].map((ref) => (
              <label key={ref} className="wrap-anywhere">
                <input
                  type="checkbox"
                  checked={!omitted.has(ref)}
                  onChange={(event) => {
                    const next = new Set(omitted);
                    if (event.target.checked) next.delete(ref);
                    else next.add(ref);
                    setOmitted(next);
                    setMessage('');
                  }}
                />{' '}
                {ref}
              </label>
            ))}
          </fieldset>
          <h3 ref={finalHeading} tabIndex={-1} className="text-lg font-semibold">
            Final handoff
          </h3>
          <p aria-live="polite">
            Observations {claims.length} · Sources {preview.sources} · Code references{' '}
            {preview.count - preview.sources} · Writers{' '}
            {attribution && claims.length ? 'included' : 'omitted'} · {preview.bytes} bytes
          </p>
          {!pending && preview.unsupported.length > 0 && (
            <div className="flex flex-col items-start gap-2 rounded-md bg-warning-soft p-3">
              <p role="alert" className="text-warning">
                {preview.unsupported.length === 1
                  ? `Observation ${preview.unsupported[0]} is`
                  : `Observations ${preview.unsupported.join(', ')} are`}{' '}
                unsupported in this copy because the last citation was left out. Copy with the
                “Evidence omitted · No citation included” label, review individual observations or
                omit all unsupported observations.
              </p>
              <Button
                disabled={busy}
                onClick={() => {
                  const next = new Set(removed);
                  draft.claims.forEach((claim, index) => {
                    if (supportFor(claim, omitted).unsupported) next.add(index);
                  });
                  setRemoved(next);
                  setMessage('Unsupported observations omitted.');
                  finalHeading.current?.focus();
                }}
              >
                Omit unsupported observations
              </Button>
            </div>
          )}
          {pending ? (
            <fieldset className="flex min-w-0 flex-col gap-3 rounded-md border border-line p-3">
              <legend className="font-semibold">Keep in the handoff</legend>
              <p>Untick an observation to remove it. Each one you keep includes the label shown.</p>
              {affected?.map(({ index, claim, qualification }, position) => (
                <label key={index} className="wrap-anywhere">
                  <input
                    autoFocus={position === 0}
                    type="checkbox"
                    checked={!pending.has(index)}
                    onChange={(event) => {
                      const next = new Set(pending);
                      if (event.target.checked) next.delete(index);
                      else next.add(index);
                      setPending(next);
                    }}
                  />{' '}
                  {claim.words}
                  <span className="block pl-5 text-sm text-fg-muted">{qualification}</span>
                </label>
              ))}
              <div className="flex flex-wrap gap-3">
                <Button onClick={() => finishReview(pending)}>Apply changes</Button>
                <Button onClick={() => finishReview()}>Cancel changes</Button>
              </div>
            </fieldset>
          ) : affected?.length ? (
            <Button
              className="self-start"
              disabled={busy}
              onClick={() => {
                setPending(removed);
                setMessage('');
              }}
            >
              Review omissions
            </Button>
          ) : null}
          {preview.text ? (
            <pre
              aria-label="Exact text to copy"
              tabIndex={0}
              className="max-h-96 overflow-auto rounded-md border border-line p-3 text-sm wrap-anywhere whitespace-pre-wrap"
            >
              {preview.text}
            </pre>
          ) : (
            <p>Choose at least one observation to copy.</p>
          )}
        </>
      )}
      <p role="status">{busy ? 'Checking the note and your access…' : message}</p>
      <div className="flex flex-wrap gap-3">
        <Button
          variant="primary"
          disabled={!key || busy || !!pending || preview?.text === ''}
          onClick={() => void check()}
        >
          {preview ? 'Copy handoff' : 'Preview handoff'}
        </Button>
        <Button onClick={close}>Back to pictures</Button>
      </div>
    </section>
  );
}
