import { expect, it } from 'vitest';

import { plainPng } from './png';
import { WebmWriter } from './webm';

const track = { codec: 'V_VP9', width: 320, height: 180, fps: 30 } as const;
const hex = (bytes: Uint8Array) =>
  Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('');
const bytesOf = async (blob: Blob) => new Uint8Array(await blob.arrayBuffer());

// The whole file is read back by a parser of its own in check.mjs, and played and decoded
// by a browser. These are the writer's own rules.

it('writes a silent file whose lengths add up, and names no more than the format demands', async () => {
  const writer = new WebmWriter(track);
  writer.add({ ms: 0, key: true, data: Uint8Array.of(0xaa, 0xbb) });
  writer.add({ ms: 33, key: false, data: Uint8Array.of(0xcc) });
  writer.add({ ms: 2000, key: true, data: Uint8Array.of(0xdd) });
  const blob = writer.finish(2033);
  expect(blob.type).toBe('video/webm');
  const bytes = await bytesOf(blob);
  const all = hex(bytes);
  // The segment's length is the rest of the file.
  const segment = all.indexOf('18538067') / 2;
  expect(new DataView(bytes.buffer).getUint32(segment + 8)).toBe(bytes.length - segment - 12);
  // One track entry, of type 1 (video); two clusters, and an index entry for each.
  expect(all.split('830100000000000001' + '01')).toHaveLength(2);
  expect(all.split('1f43b675')).toHaveLength(3);
  expect(all.split('bb01000000')).toHaveLength(3);
  // The pictures in their order, each with track 1, its time and whether it stands alone.
  const at = ['81000080aabb', '81002100cc', '81000080dd'].map((block) => all.indexOf(block));
  expect(at.every((v, i) => v > (at[i - 1] ?? 0))).toBe(true);
  // Its words: the type, the writer twice, no language, and the codec. Then none is left.
  const words = /webm|Exograph|und|V_VP9/g;
  const text = new TextDecoder('latin1').decode(bytes);
  expect(text.match(words)).toEqual(['webm', 'Exograph', 'Exograph', 'und', 'V_VP9']);
  expect(text.replace(words, '\n').match(/[A-Za-z\d]{4,}/g)).toBeNull();
});

it('refuses pictures out of order, and a start that needs another picture', () => {
  const data = Uint8Array.of(1);
  const writer = new WebmWriter(track);
  expect(() => writer.add({ ms: 0, key: false, data })).toThrow('first picture');
  writer.add({ ms: 10, key: true, data });
  expect(() => writer.add({ ms: 10, key: true, data })).toThrow('order');
  expect(() => writer.add({ ms: 9, key: false, data })).toThrow('order');
  expect(writer.pictures).toBe(1);
});

it('starts a new cluster before a time outgrows its 16 bits', async () => {
  const writer = new WebmWriter(track);
  const data = Uint8Array.of(1);
  for (const ms of [0, 30_000, 30_001, 60_000]) writer.add({ ms, key: ms === 0, data });
  const all = hex(await bytesOf(writer.finish(60_033)));
  expect(all.split('1f43b675')).toHaveLength(3);
});

it('keeps of a PNG what draws it', async () => {
  const part = (type: string, ...data: number[]) => [
    ...[0, 0, 0, data.length],
    ...Array.from(type, (c) => c.charCodeAt(0)),
    ...data,
    ...[9, 9, 9, 9],
  ];
  const signature = [0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a];
  const head = part('IHDR', 1, 2);
  const [pixels, end] = [part('IDAT', 3), part('IEND')];
  const notes = ['tEXt', 'iTXt', 'zTXt', 'eXIf', 'tIME', 'iCCP', 'pHYs'].flatMap((t) => part(t, 7));
  const blob = plainPng(
    Uint8Array.from([...signature, ...head, ...notes, ...pixels, ...notes, ...end, 42]),
  );
  if (!blob) throw new Error('a whole PNG was refused');
  expect(blob.type).toBe('image/png');
  expect([...(await bytesOf(blob))]).toEqual([...signature, ...head, ...pixels, ...end]);
  // Cut short, or something else.
  expect(plainPng(Uint8Array.from([...signature, ...head, ...pixels]))).toBeNull();
  expect(plainPng(Uint8Array.from([...signature, ...head.slice(0, -5)]))).toBeNull();
  expect(plainPng(Uint8Array.from([1, 2, 3]))).toBeNull();
});
