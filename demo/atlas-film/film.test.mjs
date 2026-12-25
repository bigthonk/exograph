// node --test demo/atlas-film/film.test.mjs
//
// With EXOGRAPH_BIN set to an exograph that has the UI, this also films the story at a few
// frames a second. Without it, that part is skipped.

import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import {
  cpSync,
  existsSync,
  mkdtempSync,
  readFileSync,
  readdirSync,
  rmSync,
  writeFileSync,
} from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { describe, test } from 'node:test';

import { FRAMINGS, record } from './record.mjs';
import { captions, still, timeline, transcript } from './story.mjs';

const HERE = import.meta.dirname;
const read = (...path) => readFileSync(join(HERE, ...path), 'utf8');
const story = JSON.parse(read('story.json'));
const binary = process.env.EXOGRAPH_BIN;
const filmed = { skip: binary ? false : 'EXOGRAPH_BIN names no exograph' };

/** The story with one scene changed. */
const changed = (id, change) => ({
  ...story,
  scenes: story.scenes.map((scene) => (scene.id === id ? { ...scene, ...change } : scene)),
});

function scratch(t) {
  const folder = mkdtempSync(join(tmpdir(), 'atlas-film-test-'));
  t.after(() => rmSync(folder, { recursive: true, force: true }));
  return folder;
}

test('the scenes follow each other without a gap, in 15 to 30 seconds', () => {
  const scenes = timeline(story);
  assert.deepEqual(
    scenes.map((scene) => scene.id),
    ['overview', 'link', 'focus', 'evidence', 'return'],
  );
  assert.equal(scenes[0].start, 0);
  for (let i = 1; i < scenes.length; i++) assert.equal(scenes[i].start, scenes[i - 1].end);
  assert.ok(scenes.at(-1).end >= 15 && scenes.at(-1).end <= 30);
});

test('a story that cannot be filmed or read is refused', () => {
  const refused = (bad, why) => assert.throws(() => timeline(bad), why);
  refused({ ...story, scenes: story.scenes.toReversed() }, /in that order/);
  refused({ ...story, scenes: story.scenes.slice(1) }, /in that order/);
  const joined = story.scenes.with(1, { ...story.scenes[1], id: 'overview,link' }).slice(1);
  refused({ ...story, scenes: joined }, /in that order/);
  refused(changed('link', { seconds: '5' }), /length in seconds/);
  refused(changed('link', { seconds: 0 }), /length in seconds/);
  // Its still is taken two seconds in, and its line has to finish growing.
  refused(changed('link', { seconds: 2, caption: 'New link.' }), /3 or more/);
  refused({ ...story, poster: 'Focus' }, /the poster is the id of a scene/);
  refused({ ...story, poster: undefined }, /the poster is the id of a scene/);
  refused(changed('link', { caption: ' ' }), /caption as one line/);
  refused(changed('link', { caption: 'One line.\n\nAnother.' }), /caption as one line/);
  refused(changed('link', { shows: undefined }), /shows as one line/);
  refused(changed('return', { caption: 'word '.repeat(20) }), /too long to read/);
  refused(changed('evidence', { seconds: 20 }), /37.5 s in all/);
  const least = [1, 3, 2.5, 5.5, 2.5];
  const quick = story.scenes.map((s, i) => ({ ...s, seconds: least[i], caption: 'Short.' }));
  refused({ ...story, scenes: quick }, /14.5 s in all/);
});

test('the caption file holds each caption for as long as its scene', () => {
  const vtt = captions([
    { start: 0, end: 4, caption: 'First.' },
    { start: 4, end: 63.25, caption: 'A < B & C' },
  ]);
  assert.equal(
    vtt,
    'WEBVTT\n\n00:00:00.000 --> 00:00:04.000\nFirst.\n\n00:00:04.000 --> 00:01:03.250\nA &lt; B &amp; C\n',
  );
});

test('the transcript has the picture and the words of every scene', () => {
  const scenes = timeline(story);
  const page = transcript(story, scenes, 'vertical');
  assert.ok(page.includes(story.label));
  const odd = { ...scenes[0], shows: 'Two [plan] lines.' };
  assert.ok(transcript(story, [odd], 'vertical').includes('![Two \\[plan\\] lines.]('));
  scenes.forEach((scene, i) => {
    assert.ok(page.includes(`## ${i + 1}. ${scene.caption}`));
    assert.ok(page.includes(`![${scene.shows}](${still('vertical', scene, i)})`));
  });
});

test('the fixture is small, invented and holds what the story names', () => {
  const vault = join(HERE, 'root/vaults', story.vault);
  const files = readdirSync(vault, { recursive: true })
    .map((name) => name.replaceAll('\\', '/'))
    .filter((name) => !name.startsWith('.exograph'));
  const notes = files.filter((name) => name.endsWith('.md') && !name.startsWith('sources/'));
  assert.equal(notes.length, story.notes);
  assert.ok(!files.some((name) => name.endsWith('.lock')));
  for (const path of [story.write.to, story.decision.path, ...story.write.reads]) {
    assert.ok(files.includes(path), path);
  }
  const decision = read('root/vaults', story.vault, story.decision.path);
  for (const words of [
    story.decision.replaced,
    story.decision.current,
    `[[${story.decision.source}]]`,
  ]) {
    assert.ok(decision.includes(words), words);
  }
  // The film shows the link form, so the fixture does not have it yet.
  assert.ok(
    !read('root/vaults', story.vault, story.write.to).includes(`[[${story.decision.note}]]`),
  );

  const all = readdirSync(join(HERE, 'root'), { recursive: true, withFileTypes: true })
    .filter((entry) => entry.isFile())
    .map((entry) => readFileSync(join(entry.parentPath, entry.name), 'utf8'))
    .join('\n');
  // No home folder, address, web link or token.
  assert.doesNotMatch(
    all,
    /\/(home|Users)\/|\w@\w+\.\w|https?:|\b(sk|ghp|gho|xox[a-z])[-_]\w|BEGIN .*KEY/,
  );
});

test('a wrong option is refused before anything is recorded', async (t) => {
  const out = join(scratch(t), 'film');
  const refused = (options, why) =>
    assert.rejects(record({ binary: process.execPath, out, ...options }), why);
  await refused({ fps: 0 }, /--fps/);
  await refused({ fps: 2.5 }, /--fps/);
  await refused({ fps: Number('fast') }, /--fps/);
  await refused({ framings: ['square'] }, /--framing/);
  await refused({ framings: [] }, /--framing/);
  await refused({ framings: ['vertical', 'vertical'] }, /each at most once/);
  await refused({ binary: join(HERE, 'no-such-binary') }, /no binary at/);
  assert.ok(!existsSync(out));
});

describe('filming', { ...filmed, concurrency: true }, () => {
  test('the film, its stills and its texts are recorded in both framings', async (t) => {
    const out = scratch(t);
    const film = await record({ binary, out, fps: 4 });
    const expected = ['atlas.vtt'];
    for (const [framing, { size }] of Object.entries(FRAMINGS)) {
      const stills = timeline(story).map((scene, i) => still(framing, scene, i));
      const poster = `atlas-${framing}-poster.png`;
      expected.push(`atlas-${framing}.md`, `atlas-${framing}.webm`, poster, ...stills);
      const pictures = stills.map((name) => readFileSync(join(out, name)));
      for (const png of pictures) {
        assert.deepEqual({ width: png.readUInt32BE(16), height: png.readUInt32BE(20) }, size);
      }
      // Five different pictures, and the poster is one of them.
      assert.equal(new Set(pictures.map((png) => png.toString('base64'))).size, 5);
      const at = story.scenes.findIndex((scene) => scene.id === story.poster);
      assert.ok(readFileSync(join(out, poster)).equals(pictures[at]));
    }
    assert.deepEqual(readdirSync(out).sort(), [...expected, 'film.json'].sort());
    assert.deepEqual(Object.keys(film.files).sort(), expected.sort());
    for (const [name, { bytes, sha256 }] of Object.entries(film.files)) {
      const data = readFileSync(join(out, name));
      assert.equal(data.length, bytes);
      assert.equal(createHash('sha256').update(data).digest('hex'), sha256);
    }
    assert.deepEqual(JSON.parse(readFileSync(join(out, 'film.json'), 'utf8')), film);
    // Nothing written names the machine it was made on.
    for (const name of ['film.json', 'atlas.vtt', 'atlas-vertical.md', 'atlas-landscape.md']) {
      assert.doesNotMatch(
        readFileSync(join(out, name), 'utf8'),
        /\/(home|Users|tmp)\/|127\.0\.0\.1|token/,
      );
    }
  });

  test('a story the app does not show makes no film', async (t) => {
    const from = scratch(t);
    const out = join(from, 'film');
    cpSync(join(HERE, 'root'), join(from, 'root'), { recursive: true });
    const wrong = { ...story, decision: { ...story.decision, evidence: 'The build is late.' } };
    writeFileSync(join(from, 'story.json'), JSON.stringify(wrong));
    await assert.rejects(
      record({ binary, out, from, fps: 4, framings: ['landscape'] }),
      /The build is late/,
    );
    assert.ok(!existsSync(join(out, 'film.json')));
  });
});
