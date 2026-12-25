// The words and the times of the film: checks of story.json, and the texts made from it.

/** A caption stays at least this long for each of its characters: 17 a second is a common limit. */
const CHARACTERS_A_SECOND = 17;
/** The scenes, each with the least seconds that what happens in it takes (`script` in record.mjs). */
const SCENES = { overview: 1, link: 3, focus: 2.5, evidence: 5.5, return: 2.5 };

export const LENGTH = { least: 15, most: 30 };

/** The scenes with their start and end in seconds. Throws on a story that cannot be filmed. */
export function timeline(story) {
  const ids = story.scenes.map((scene) => scene.id);
  const known = Object.keys(SCENES);
  if (ids.length !== known.length || ids.some((id, i) => id !== known[i])) {
    throw new Error(`story.json: the scenes are ${known.join(', ')}, in that order`);
  }
  if (!ids.includes(story.poster)) throw new Error('story.json: the poster is the id of a scene');
  let at = 0;
  const scenes = story.scenes.map((scene) => {
    const { id, seconds, caption, shows } = scene;
    if (!(typeof seconds === 'number' && seconds >= SCENES[id])) {
      throw new Error(`story.json: ${id} needs its length in seconds, ${SCENES[id]} or more`);
    }
    for (const [name, text] of Object.entries({ caption, shows })) {
      if (typeof text !== 'string' || text.trim() === '' || /[\r\n]|-->/.test(text)) {
        throw new Error(`story.json: ${id} needs ${name} as one line of text`);
      }
    }
    if (caption.length / seconds > CHARACTERS_A_SECOND) {
      throw new Error(`story.json: the caption of ${id} is too long to read in ${seconds} s`);
    }
    const start = at;
    at += seconds;
    return { ...scene, start, end: at };
  });
  if (at < LENGTH.least || at > LENGTH.most) {
    throw new Error(
      `story.json: ${at} s in all, and the film takes ${LENGTH.least} to ${LENGTH.most}`,
    );
  }
  return scenes;
}

/** Seconds as WebVTT writes them: 00:00:04.500. */
export function stamp(seconds) {
  const ms = Math.round(seconds * 1000);
  const part = (n, size = 2) => String(n).padStart(size, '0');
  return `${part(Math.floor(ms / 3_600_000))}:${part(Math.floor(ms / 60_000) % 60)}:${part(Math.floor(ms / 1000) % 60)}.${part(ms % 1000, 3)}`;
}

const escaped = (text) =>
  text.replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;');

export function captions(scenes) {
  const cues = scenes.map(
    (scene) => `${stamp(scene.start)} --> ${stamp(scene.end)}\n${escaped(scene.caption)}\n`,
  );
  return `WEBVTT\n\n${cues.join('\n')}`;
}

/** The film as a page that never moves: each still with its caption and what it shows. */
export function transcript(story, scenes, framing) {
  const parts = scenes.map(
    (scene, i) =>
      `## ${i + 1}. ${scene.caption}\n\n${stamp(scene.start).slice(3, 8)} to ${stamp(scene.end).slice(3, 8)}\n\n![${scene.shows.replace(/[[\]\\]/g, '\\$&')}](${still(framing, scene, i)})\n\n${scene.shows}\n`,
  );
  return `# ${story.title}\n\n${story.label}. The film is silent. This page tells the same story without motion.\n\n${parts.join('\n')}`;
}

export function still(framing, scene, index) {
  return `atlas-${framing}-${index + 1}-${scene.id}.png`;
}
