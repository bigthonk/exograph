import { expect, it } from 'vitest';
import { noteLoc, obsLine } from '../provenance/testing';
import { decisionText } from './decisionText';

const anchor = 'code://example.test/payments/src/retry.rs#MAX_RETRIES@abc1234';
const pointer = '[[Refund window#^d7e2abc9b87a]]';
const line = obsLine({
  loc: noteLoc(11, 'a1b2c3d4e5f6'),
  anchors: [{ anchor, line: 11, basis: 'symbol', drift: 'none' }],
  pointers: [
    { type: 'supersedes', target: 'Refund window', line_id: 'd7e2abc9b87a', resolved: true },
  ],
});

it.each([
  [`Retries are capped in ${anchor}`],
  [`The window is 45 days, replacing ${pointer}`],
  [`Use ${anchor} on a retry.`],
  [pointer],
  [anchor],
])('preserves a reference required by %s', (text) => {
  expect(decisionText({ line, raw: `- [fact] ${text} #stated` })).toBe(text);
});

it('moves only references appended to a complete statement into its evidence', () => {
  expect(decisionText({ line, raw: `- [supersedes] Try once. ${pointer} ${anchor} #stated` })).toBe(
    'Try once.',
  );
});
