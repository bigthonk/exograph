// Every state of the panel over the real map, with an invented memory that lives in this
// page. The buttons stand for the server and the assistant; the panel itself has no way to
// save anything.

import { useState } from 'react';

import type { Session } from '../../../api/generated';
import type { StreamStatus } from '../../../live/types';
import { Button } from '../../../components/Button';
import { NO_FILTERS, type Filters } from '../../model';
import { FAILURES, LocalMemory, SESSION } from '../testing';
import { Mount } from './Mount';

/** The index needs this long after a write here, so that the wait can be seen. */
const INDEXING_MS = 4000;

interface Case {
  name: string;
  session?: Session;
  failure?: keyof typeof FAILURES;
  saved?: true;
  startAt?: string;
  startFilters?: Filters;
  stream?: StreamStatus;
}

const CASES: readonly Case[] = [
  { name: 'Empty' },
  { name: 'Read only', session: { ...SESSION, vaults: { ...SESSION.vaults, write: [] } } },
  { name: 'Hosted', session: { ...SESSION, mode: 'hosted' } },
  { name: 'Live updates lost', stream: 'lost' },
  { name: 'Offline', failure: 'offline' },
  { name: 'Refused', failure: 'denied' },
  { name: 'No vault in reach', session: { ...SESSION, vaults: { read: [], write: [] } } },
  { name: 'Busy', failure: 'busy' },
  { name: 'Index starting', failure: 'starting' },
  { name: 'Past date', startAt: '2026-01-01', saved: true },
  { name: 'Filtered', startFilters: { ...NO_FILTERS, drifted: true }, saved: true },
];

function begin(chosen: Case) {
  const memory = new LocalMemory();
  if (chosen.failure) memory.failure = FAILURES[chosen.failure];
  if (chosen.saved) memory.save();
  return { chosen, memory };
}

export function Example() {
  const [run, setRun] = useState(() => ({ n: 0, ...begin({ name: 'Empty' }) }));
  const [log, setLog] = useState('');
  const { session = SESSION, startAt, startFilters, stream } = run.chosen;
  return (
    <main className="flex h-screen flex-col gap-3 bg-bg p-4 text-fg">
      <h1 className="text-xl">A first memory on the Atlas</h1>
      <div className="flex flex-wrap items-center gap-2" role="group" aria-label="Example">
        {CASES.map((item) => (
          <Button
            key={item.name}
            aria-pressed={item.name === run.chosen.name}
            className="aria-pressed:border-accent"
            onClick={() => {
              setRun({ n: run.n + 1, ...begin(item) });
              setLog('');
            }}
          >
            {item.name}
          </Button>
        ))}
        <Button
          variant="primary"
          onClick={() => {
            run.memory.save(INDEXING_MS);
          }}
        >
          An assistant saves a note
        </Button>
      </div>
      <p role="log" className="text-sm text-fg-muted">
        {log}
      </p>
      <div className="min-h-0 flex-1">
        <Mount
          key={run.n}
          source={run.memory}
          session={session}
          startAt={startAt ?? null}
          {...(startFilters ? { startFilters } : {})}
          {...(stream ? { stream } : {})}
          onAdd={() => {
            setLog('The page would open quick capture here.');
          }}
          onFirstMemory={({ vault, note }) => {
            setLog(`First memory: ${note ?? 'a note'} in ${vault}`);
          }}
        />
      </div>
    </main>
  );
}
