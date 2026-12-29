import { useEffect, useId, useRef, useState } from 'react';

import { useApi, useReadySession } from '../../app/session-context';
import { Button } from '../../components/Button';
import { parseLine } from '../../provenance';
import type { ActivityFilters, ActivityWrite } from '../data';
import { placeKey } from './records';
import { snapshot, type Log } from './snapshot';
import type { ValueInput } from './types';
import { ActivityValue } from './ValueView';

interface SnapshotResult {
  input: ValueInput;
  texts: ReadonlyMap<string, string>;
}

function verifiedTexts(
  input: ValueInput,
  writes: readonly ActivityWrite[],
): ReadonlyMap<string, string> {
  const texts = new Map<string, string>();
  if (input.lines.state !== 'read') return texts;
  const visible = new Map<string, Set<string>>();
  for (const line of input.lines.records) {
    if (input.readable.includes(line.loc.vault) && line.write_id) {
      const key = placeKey(line.loc);
      const ids = visible.get(key) ?? new Set<string>();
      ids.add(line.write_id);
      visible.set(key, ids);
    }
  }
  for (const write of writes) {
    if (!input.readable.includes(write.vault)) continue;
    for (const line of write.lines) {
      const key = placeKey({ vault: write.vault, note: write.note, line_id: line.line_id });
      if (!visible.get(key)?.has(write.write_id)) continue;
      const body = (parseLine(line.text).body || line.text).trim();
      if (body && !texts.has(key)) texts.set(key, body);
    }
  }
  return texts;
}

export function ActivitySnapshot({ filters, log }: { filters: ActivityFilters; log: Log }) {
  const session = useReadySession();
  const api = useApi();
  const id = useId();
  const request = useRef<AbortController | null>(null);
  const [result, setResult] = useState<SnapshotResult | 'loading' | 'failed' | null>(null);
  useEffect(() => () => request.current?.abort(), []);

  function toggle() {
    if (result) {
      request.current?.abort();
      setResult(null);
      return;
    }
    const controller = new AbortController();
    request.current = controller;
    const writes = [...log.items];
    setResult('loading');
    void snapshot(api, session, filters, log, controller.signal).then(
      (input) => {
        if (!controller.signal.aborted) setResult({ input, texts: verifiedTexts(input, writes) });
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
          <Report input={result.input} texts={result.texts} />
        ) : null}
      </div>
    </div>
  );
}

function Report({ input, texts }: { input: ValueInput; texts: ReadonlyMap<string, string> }) {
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
        wordsOf={(place) => {
          const key = placeKey(place);
          const text = texts.get(key);
          if (replaced.has(key)) return text ? `${text} (Replaced line)` : 'Replaced line';
          return text;
        }}
      />
    </>
  );
}
