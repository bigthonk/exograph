import { useEffect, useId, useRef, useState } from 'react';

import { useApi, useReadySession } from '../../app/session-context';
import { Button } from '../../components/Button';
import type { ActivityFilters } from '../data';
import { placeKey } from './records';
import { snapshot, type Log } from './snapshot';
import type { ValueInput } from './types';
import { ActivityValue } from './ValueView';

export function ActivitySnapshot({ filters, log }: { filters: ActivityFilters; log: Log }) {
  const session = useReadySession();
  const api = useApi();
  const id = useId();
  const request = useRef<AbortController | null>(null);
  const [result, setResult] = useState<ValueInput | 'loading' | 'failed' | null>(null);
  useEffect(() => () => request.current?.abort(), []);

  function toggle() {
    if (result) {
      request.current?.abort();
      setResult(null);
      return;
    }
    const controller = new AbortController();
    request.current = controller;
    setResult('loading');
    void snapshot(api, session, filters, log, controller.signal).then(
      (input) => {
        if (!controller.signal.aborted) setResult(input);
      },
      () => {
        if (!controller.signal.aborted) setResult('failed');
      },
    );
  }

  return (
    <div className="mb-5">
      <Button aria-controls={id} aria-expanded={result !== null} onClick={toggle}>
        {result ? 'Hide recall and citations' : 'Inspect recall and citations'}
      </Button>
      <div id={id} hidden={!result} className="mt-3">
        {result === 'loading' ? (
          <p role="status">Checking visible records…</p>
        ) : result === 'failed' ? (
          <p role="alert">Records unavailable. Check the dates and reopen to try again.</p>
        ) : result ? (
          <Report input={result} />
        ) : null}
      </div>
    </div>
  );
}

function Report({ input }: { input: ValueInput }) {
  const replaced = new Set(
    input.lines.state === 'read'
      ? input.lines.records
          .filter((line) => line.superseded_by?.some((by) => input.readable.includes(by.vault)))
          .map((line) => placeKey(line.loc))
      : [],
  );
  return (
    <>
      <p className="mb-3 text-sm text-fg-muted">
        This snapshot checks up to 12 filtered write lines and the latest 100 visible calls. Reopen
        to refresh. Actions, time saved and outcomes are unknown.
      </p>
      <ActivityValue
        input={input}
        onlyRecallAndCitations
        wordsOf={(place) => (replaced.has(placeKey(place)) ? 'Replaced line' : undefined)}
      />
    </>
  );
}
