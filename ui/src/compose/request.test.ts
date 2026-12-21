import { describe, expect, it } from 'vitest';

import type { Lines, ObsLine, ReadResult } from '../api/generated';
import { CHECKSUM, LINES, NOTE, NOTE_READ, VAULT } from '../provenance/testing';
import { loadComposeRequest } from './request';
import { fakeApi } from './testing';

function fixture(line: ObsLine | undefined): ObsLine {
  if (!line) throw new Error('fixture');
  return line;
}
const TARGET = fixture(LINES[2]);
const LINE_ID = TARGET.loc.line_id ?? '';

/** A note read a span at a time: the target line only in span `at`. */
function spans(at: number, next: (span: number) => Lines | undefined) {
  return fakeApi((route, args) => {
    if (route !== 'read') return new Error(`unexpected ${route}`);
    const lines = (args as { lines?: Lines }).lines;
    const span = lines ? lines[0] : 0;
    const following = next(span);
    const read: ReadResult = {
      loc: { vault: VAULT, note: NOTE, checksum: CHECKSUM },
      text: NOTE_READ.text,
      truncated: following !== undefined,
      lines: span === at ? [TARGET] : [],
      ...(following ? { next: following } : {}),
    };
    return read;
  });
}

const PLACE = { vault: VAULT, note: NOTE, line_id: LINE_ID };

describe('loadComposeRequest', () => {
  it('follows `next` through a long note until the line turns up', async () => {
    const api = spans(30, (span) => [span + 1, span + 1]);
    const request = await loadComposeRequest(api, 'replace', PLACE);
    expect(request.line?.loc.line_id).toBe(LINE_ID);
    expect(request.checksum).toBe(CHECKSUM);
    expect(api.calls).toHaveLength(31);
    expect(api.calls.every((c) => (c.args as { verbosity: string }).verbosity === 'detailed')).toBe(
      true,
    );
  });

  it('says not_found when the note ends without the line', async () => {
    const api = spans(-1, (span) => (span < 3 ? [span + 1, span + 1] : undefined));
    await expect(loadComposeRequest(api, 'endorse', PLACE)).rejects.toMatchObject({
      code: 'not_found',
    });
    expect(api.calls).toHaveLength(4);
  });

  it('stops when `next` does not move on', async () => {
    const api = spans(-1, () => [5, 9]);
    await expect(loadComposeRequest(api, 'endorse', PLACE)).rejects.toMatchObject({
      code: 'not_found',
    });
    expect(api.calls).toHaveLength(2);
  });
});
