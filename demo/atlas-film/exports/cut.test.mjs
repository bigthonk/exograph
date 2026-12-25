import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { readFileSync, readdirSync } from 'node:fs';
import { join } from 'node:path';
import { test } from 'node:test';

import { captions, still, timeline, transcript } from '../story.mjs';

const read = (path) => JSON.parse(readFileSync(join(import.meta.dirname, path), 'utf8'));
const story = read('story.json');
const film = read('film.json');
const privacy = read('privacy.json');
const scenes = timeline(story);

function digest(data) {
  return {
    bytes: Buffer.byteLength(data),
    sha256: createHash('sha256').update(data).digest('hex'),
  };
}

test('the new link, the correction and its source come from the Kestrel sample', () => {
  const graph = read('../../atlas-sample/graph.json');
  const node = (id) => graph.nodes.find((n) => n.id === id);
  const edge = (source, kind, target) =>
    graph.edges.find((e) => e.source === source && e.kind === kind && e.target === target);
  assert.equal(graph.fictional, true);
  assert.equal(story.notes, graph.nodes.filter((n) => n.kind === 'note').length);
  const { decision, write } = story;
  assert.equal(write.as, 'agent:relay');
  assert.deepEqual(node('note-launch-week').ref, { vault: story.vault, note: write.to });
  assert.equal(write.title, node('note-launch-week').label);
  assert.deepEqual(node('note-launch-plan').ref, { vault: story.vault, note: decision.path });
  assert.equal(decision.note, node('note-launch-plan').label);
  const link = edge('note-launch-week', 'relates', 'note-launch-plan');
  assert.deepEqual(write.adds.relations, [
    { type: link.label.replaceAll(' ', '_'), target: decision.note },
  ]);
  assert.ok(edge('line-launch-friday', 'replaces', 'line-launch-thursday'));
  assert.equal(decision.current, node('line-launch-friday').text);
  assert.equal(decision.replaced, node('line-launch-thursday').text);
  assert.ok(edge('line-launch-friday', 'cites', 'source-rollout-call'));
  const source = node('source-rollout-call');
  assert.equal(decision.source, source.label);
  assert.ok(source.text.includes(decision.evidence));
  assert.deepEqual(write.reads, [decision.path, source.ref.note]);
});

test('the review inventory matches both cuts, their posters and accessible texts', () => {
  assert.match(story.label, /Atlas preview · fictional project · scripted assistant/);
  assert.match(film.checkout.commit, /^[a-f0-9]{40}$/);
  assert.equal(film.checkout.changed, false);
  assert.equal(film.fps, 30);
  assert.equal(film.seconds, scenes.at(-1).end);
  assert.deepEqual(film.sizes, {
    landscape: { width: 1920, height: 1080 },
    vertical: { width: 1080, height: 1920 },
  });
  assert.deepEqual(film.files['atlas.vtt'], digest(captions(scenes)));
  assert.equal(readFileSync(join(import.meta.dirname, 'atlas.vtt'), 'utf8'), captions(scenes));
  const expected = ['atlas.vtt'];
  for (const framing of Object.keys(film.sizes)) {
    const name = 'atlas-' + framing;
    const poster = name + '-poster.png';
    const images = scenes.map((scene, i) => still(framing, scene, i));
    expected.push(name + '.mp4', name + '.md', poster, ...images);
    assert.deepEqual(privacy.assets[name + '.mp4'], {
      captions: ['atlas.vtt'],
      thumbnails: [poster],
    });
    assert.deepEqual(
      film.files[poster],
      film.files[images[scenes.findIndex((s) => s.id === story.poster)]],
    );
    assert.deepEqual(film.files[name + '.md'], digest(transcript(story, scenes, framing)));
  }
  assert.deepEqual(Object.keys(film.files).sort(), expected.sort());
  assert.deepEqual(Object.keys(privacy.assets).sort(), expected);
  for (const file of Object.values(film.files)) {
    assert.ok(file.bytes > 0);
    assert.match(file.sha256, /^[a-f0-9]{64}$/);
  }
});

const media = process.env.ATLAS_MEDIA;
test('every byte of the supplied review take matches the manifest', { skip: !media }, () => {
  assert.deepEqual(readdirSync(media).sort(), Object.keys(film.files).sort());
  for (const [file, expected] of Object.entries(film.files)) {
    assert.deepEqual(digest(readFileSync(join(media, file))), expected, file);
  }
});
