import { useState } from 'react';
import { Link } from 'react-router';

import type { NoteAppendArgs, ReadResult } from '../api/generated';
import { useToolQuery } from '../api/hooks';
import { Button } from '../components/Button';
import { inspectLineHref, parseLine, rawLine } from '../provenance';

function testNote(person: string) {
  const marker = crypto.randomUUID().slice(0, 13);
  return {
    vault: `person/${person}`,
    note: `connection-${marker}.md`,
    title: `Connection ${marker}`,
    observations: [
      {
        category: 'decision',
        text: `Use ${marker} for this connection test`,
        provenance: 'stated',
        unsourced: 'setup chat',
      },
    ],
  } satisfies NoteAppendArgs;
}

function Receipt({
  data,
  test,
  actor,
  agent,
}: {
  data: ReadResult;
  test: ReturnType<typeof testNote>;
  actor: string;
  agent: string;
}) {
  const line = data.lines?.find(
    (item) =>
      item.category === 'decision' &&
      item.provenance === 'stated' &&
      item.loc.vault === test.vault &&
      item.loc.note === test.note &&
      parseLine(rawLine(data, item) ?? '').body === test.observations[0]?.text,
  );
  if (!line) {
    return <p>No matching line yet. Allow a moment for indexing and check again.</p>;
  }
  const { author, loc } = line;
  const verified =
    line.write_id &&
    author.actor === agent &&
    author.kind === 'ai' &&
    author.chain.length === 2 &&
    author.chain[0] === actor &&
    author.chain[1] === agent;
  return (
    <section aria-label="Saved note" className="space-y-2 rounded-md border border-line p-4">
      {verified ? (
        <h3 className="font-semibold text-success">Connection verified</h3>
      ) : (
        <h3 className="font-semibold text-warning">
          Unverified. Check the writer and registration, then retry after indexing.
        </h3>
      )}
      <p>
        Written by {author.actor} · {author.chain.join(' → ')}
      </p>
      <p className="font-mono">
        {loc.vault}/{loc.note}
      </p>
      <blockquote>{rawLine(data, line)}</blockquote>
      <Link className="text-accent underline" to={inspectLineHref(loc)}>
        Open in Inspector
      </Link>
    </section>
  );
}

// Remount for each selection so a late answer or an earlier note cannot verify a new setup.
export function ConnectionTest({ person, agent }: { person: string; agent: string }) {
  const [test] = useState(() => testNote(person));
  const actor = `person:${person}`;
  const prompt = `Use only the exograph MCP tools. Call status first. Stop unless the chain is ${actor} then ${agent} and ${test.vault} is writable. I choose the following test marker. Call note_append once with these exact arguments: ${JSON.stringify(test)}. Read that note back with read and report the agent, vault and line. Do not use the shell or edit files.`;
  const [copy, setCopy] = useState('');
  const [checking, setChecking] = useState(false);
  const { data, error, loading, reload } = useToolQuery(
    'read',
    checking ? { vault: test.vault, note: test.note, verbosity: 'detailed' } : null,
  );

  async function copyPrompt() {
    try {
      await navigator.clipboard.writeText(prompt);
      setCopy('Prompt copied.');
    } catch {
      setCopy('Select the prompt and copy it by hand.');
    }
  }

  return (
    <section className="space-y-3 border-t border-line pt-5">
      <h2 className="text-lg">3. Verify one saved note</h2>
      <p>
        Paste this once in a new chat and approve the test write. Keep this page open. It checks for
        a new Markdown note under <code>vaults/{test.vault}/</code> in this root.
      </p>
      <textarea
        aria-label="Test prompt"
        readOnly
        rows={6}
        value={prompt}
        onFocus={(event) => {
          event.currentTarget.select();
        }}
        className="w-full rounded-md border border-line-control bg-surface-2 p-3 font-mono text-mono"
      />
      <div className="flex flex-wrap items-center gap-3">
        <Button
          onClick={() => {
            void copyPrompt();
          }}
        >
          Copy prompt
        </Button>
        <span role="status">{copy}</span>
      </div>
      <p>After the assistant replies, read the note here.</p>
      <Button
        variant="primary"
        disabled={loading}
        onClick={() => {
          if (checking) reload();
          else setChecking(true);
        }}
      >
        Check saved note
      </Button>
      <div aria-live="polite">
        {loading ? (
          'Reading the test note…'
        ) : error ? (
          error.code === 'not_found' ? (
            'No test note yet. Check the root, agent and vault in the client, then try again.'
          ) : error.code === 'not_indexed' ? (
            'The vault index is not ready. Wait a few seconds and check again.'
          ) : (
            `Could not verify the write. ${error.message} Try checking again.`
          )
        ) : data ? (
          <Receipt data={data} test={test} actor={actor} agent={agent} />
        ) : null}
      </div>
    </section>
  );
}
