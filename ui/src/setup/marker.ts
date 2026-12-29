import type { Author, NoteAppendArgs, ReadResult } from '../api/generated';
import { parseLine, rawLine } from '../provenance';

export function testNote(vault: string) {
  const marker = crypto.randomUUID().slice(0, 13);
  return {
    vault,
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

export type TestNote = ReturnType<typeof testNote>;

export function savedLine(data: ReadResult, test: TestNote) {
  return data.lines?.find(
    (item) =>
      item.category === 'decision' &&
      item.provenance === 'stated' &&
      item.loc.vault === test.vault &&
      item.loc.note === test.note &&
      parseLine(rawLine(data, item) ?? '').body === test.observations[0]?.text,
  );
}

export function expectedWriter(author: Author, actor: string, agent: string) {
  return (
    author.actor === agent &&
    author.kind === 'ai' &&
    author.chain.length === 2 &&
    author.chain[0] === actor &&
    author.chain[1] === agent
  );
}
