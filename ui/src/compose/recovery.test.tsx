import { act, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it, vi } from 'vitest';

import { ApiError } from '../api/client';
import type { ObsLine, ReadResult, Session } from '../api/generated';
import { ADA, CHECKSUM, NOTE, VAULT } from '../provenance/testing';
import { STATUS } from '../test/fixtures';
import { Composer } from './Composer';
import { draftOwner } from './access';
import { reconcile, INCOMPLETE, type LostSave } from './recovery';
import { fakeApi, fakeTransport, signedIn, WRITER } from './testing';

const target = { vault: VAULT, note: NOTE };
const version = WRITER.server.version;
const author = {
  ...ADA,
  harness: `exograph-ui ${version}`,
  harness_trust: 'client-reported' as const,
};
const status = { author, server: { ...STATUS.server, vaults: [VAULT], write_vaults: [VAULT] } };
const before = {
  ...target,
  checksum: CHECKSUM,
  text: '# Spending\n\n## Observations\n\n',
  observations: [],
};
const raw =
  '- [decision] Approve refunds #stated (by:ada@1a2b3c4d 2026-12-20) src:[[Plan]] p.4 (2026-12-20)';
const loc = { ...target, checksum: `sha256:${'b'.repeat(64)}` };
const row: ObsLine = {
  loc: { ...loc, lines: [5, 5], line_id: 'abcd12345678' },
  author,
  written: '2026-12-20',
  date: '2026-12-20',
  category: 'decision',
  provenance: 'stated',
  sources: [{ target: 'Plan', at: 'p.4', resolved: true }],
  anchors: [],
  pointers: [],
  write_id: '123456789abc.1',
};
const after = { ...loc, text: before.text + raw + '\n', observations: [row] };
const save: LostSave = {
  before,
  owner: draftOwner(WRITER),
  version,
  args: {
    ...target,
    expected_checksum: CHECKSUM,
    observations: [
      {
        category: 'decision',
        text: 'Approve refunds',
        provenance: 'stated',
        sources: [{ title: 'Plan', at: 'p.4' }],
      },
    ],
  },
};

it('matches the sent evidence, observation date, effective dates and human author', () => {
  const check = (line: ObsLine, text = after.text) =>
    reconcile(save, { ...after, observations: [line], text }, author);
  expect(check(row)).toMatchObject({ number: 5, write: row.write_id, raw });
  expect(check(row, after.text.replace('p.4', 'p.5'))).toMatch(/No new observation/);
  expect(check(row, after.text.replace('(2026-12-20)', '(2026-12-19)'))).toMatch(
    /No new observation/,
  );
  expect(check(row, after.text.replace('Approve', '@effective:2027 Approve'))).toMatch(
    /No new observation/,
  );
  expect(check({ ...row, author: { ...author, harness: 'other' } })).toMatch(/different author/);
  expect(check({ ...row, author: { ...author, origin: 'implicit' } })).toBe(INCOMPLETE);
  expect(check({ ...row, write_id: '' })).toBe(INCOMPLETE);
  expect(check(row, after.text.replace('Spending', 'Other'))).toMatch(/original revision/);
  const textOnly = { ...save, before: { ...target, checksum: CHECKSUM, text: before.text } };
  expect(reconcile(textOnly, after, author)).toMatch(/Without the original write details/);
});

it('allows a later unrelated append, but refuses competing, shared, or reused write IDs', () => {
  const other: ObsLine = {
    ...row,
    loc: { ...row.loc, lines: [6, 6], line_id: 'abcdefabcdef' },
    write_id: 'aaaaaaaaaaaa.1',
  };
  const extra = raw.replace('Approve refunds', 'Other');
  const check = (line: ObsLine, text: string) =>
    reconcile(
      save,
      {
        ...after,
        text: after.text + text + '\n',
        observations: [row, line],
      },
      author,
    );
  expect(check(other, extra)).toMatchObject({ number: 5 });
  const pending = { ...other };
  delete pending.write_id;
  delete pending.written;
  expect(check(pending, extra)).toMatchObject({ number: 5 });
  expect(check({ ...pending, author: { ...author, cut: true } }, extra)).toMatchObject({
    number: 5,
  });
  expect(check(pending, raw)).toBe(INCOMPLETE);
  expect(check({ ...other, write_id: '123456789abc.1' }, extra)).toMatch(/shared write/);
  const same = { ...other, loc: { ...row.loc, lines: [6, 6] as [number, number] } };
  expect(check(same, raw)).toMatch(/Multiple new/);
  const prior = {
    ...save,
    before: after,
    args: { ...save.args, expected_checksum: after.checksum },
  };
  const current = { ...after, checksum: CHECKSUM, text: after.text + raw + '\n' };
  expect(reconcile(prior, { ...current, observations: [row, same] }, author)).toMatchObject({
    number: 6,
    shared: true,
    write: other.write_id,
  });
  // Indexing can attach a record to an older occurrence after the original read.
  const { write_id: recorded, ...unindexed } = row;
  const lagged = { ...prior, before: { ...after, observations: [unindexed] } };
  expect(reconcile(lagged, after, author)).toMatch(/unchanged/);
  expect(reconcile(lagged, { ...current, observations: [row, same] }, author)).toMatchObject({
    number: 6,
    write: other.write_id,
  });
  expect(reconcile(prior, { ...after, observations: [unindexed] }, author)).toMatch(
    /Earlier observations/,
  );
  expect(recorded).toBe('123456789abc.1');
  expect(
    reconcile(
      prior,
      {
        ...current,
        observations: [
          { ...same, loc: row.loc },
          { ...row, loc: same.loc },
        ],
      },
      author,
    ),
  ).toMatch(/Earlier observations/);
  expect(
    reconcile(
      prior,
      { ...current, observations: [row, { ...same, write_id: '123456789abc.1' }] },
      author,
    ),
  ).toMatch(/shared write/);
});

it('preserves the leading empty CRLF line when a save creates the observations section', () => {
  const original = { ...before, text: '\r\n# Spending' };
  const current = {
    ...after,
    text: `\r\n# Spending\r\n\r\n## Observations\r\n\r\n${raw}\r\n`,
    observations: [{ ...row, loc: { ...row.loc, lines: [6, 6] as [number, number] } }],
  };
  expect(reconcile({ ...save, before: original }, current, author)).toMatchObject({ number: 6 });
});

it('checks the original append after edits, discards stale results and never writes on check', async () => {
  const user = userEvent.setup();
  const result: ReadResult = { loc, text: after.text, lines: [row], truncated: false };
  let read: ReadResult | Error | Promise<ReadResult> = result;
  const api = fakeApi((tool) =>
    tool === 'status' ? status : tool === 'read' ? read : new Error('unexpected'),
  );
  const transport = fakeTransport({
    read: (_, session) =>
      session === 's1'
        ? { loc: { ...target, checksum: CHECKSUM }, text: before.text, lines: [], truncated: false }
        : result,
    append: () => new ApiError(0, 'network', 'interrupted'),
  });
  const cancel = vi.fn();
  const done = vi.fn();
  const form = (session: Session) =>
    signedIn(
      <Composer
        request={{ ...target, checksum: CHECKSUM, title: 'Spending', kind: 'new' }}
        onCancel={cancel}
        onDone={done}
      />,
      { api, session, transport },
    );
  const view = render(form(WRITER));
  const field = await screen.findByLabelText('Text');
  await user.type(screen.getByLabelText('Category'), 'decision');
  await user.type(field, 'Approve refunds');
  await user.type(screen.getByLabelText('Source 1 title'), 'Plan');
  await user.type(screen.getByLabelText('Source 1 place'), 'p.4');
  await user.click(screen.getByRole('button', { name: 'Append' }));
  const region = await screen.findByRole('region', { name: 'Last save' });
  const check = () => user.click(within(region).getByRole('button'));
  await user.type(field, ' tomorrow');
  const calls = transport.calls.slice();
  await check();
  expect(region).toHaveTextContent(raw);
  expect(within(region).getByRole('link')).toHaveAttribute(
    'href',
    '/inspect?vault=team%2Fplatform&note=decisions%2Frefund-window.md&line=abcd12345678',
  );
  expect(api.calls.slice(-2)).toEqual([
    { tool: 'status', args: { verbosity: 'detailed' } },
    { tool: 'read', args: { ...target, verbosity: 'detailed' } },
  ]);
  for (const [answer, message] of [
    [
      { loc: { ...target, checksum: CHECKSUM }, text: before.text, lines: [], truncated: false },
      /original revision is unchanged/,
    ],
    [new ApiError(0, 'network', 'private'), /online/],
    [new ApiError(404, 'not_found', 'private'), /missing or access/],
    [{ ...result, cut: true }, /incomplete/],
    [{ ...result, loc: { ...loc, vault: 'other' } }, /missing or access/],
    [{ ...result, lines: [] }, /original revision/],
  ] satisfies Array<[ReadResult | Error, RegExp]>) {
    read = answer;
    await check();
    expect(region).toHaveTextContent(message);
    expect(region).not.toHaveTextContent(/private|123456789abc/);
    expect(within(region).queryByRole('link')).toBeNull();
  }
  const count = api.calls.length;
  vi.spyOn(api, 'session').mockResolvedValueOnce({ ...WRITER, vaults: { read: [], write: [] } });
  await check();
  expect(region).toHaveTextContent(/access has changed/);
  expect(api.calls).toHaveLength(count);
  expect(field).toHaveValue('Approve refunds tomorrow');
  let release = () => {};
  read = new Promise((resolve) => {
    release = () => resolve(result);
  });
  await check();
  view.rerender(
    form({ ...WRITER, caller: { ...WRITER.caller, actor: 'person:bob', chain: ['person:bob'] } }),
  );
  await act(async () => {
    release();
    await Promise.resolve();
  });
  expect(cancel).toHaveBeenCalledOnce();
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(transport.calls).toEqual([...calls, { op: 'close', session: 's2' }]);
  expect(transport.appends()).toHaveLength(1);
  expect(done).not.toHaveBeenCalled();
});
