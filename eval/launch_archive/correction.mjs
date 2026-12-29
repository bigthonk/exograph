// A bookmark made before the correction must still explain both decisions.
import assert from 'node:assert/strict';
import { mkdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';

const vault = 'person/alice';
const note = 'ferry.md';
const title = 'Ferry';
const original = {
  text: 'Take the Thursday ferry.',
  date: '2026-01-02',
  source: 'First timetable',
  path: 'sources/first.md',
  passage: 'Thursday departure from the east quay.',
};
const revised = {
  text: 'Take the Friday ferry.',
  date: '2026-01-05',
  source: 'Revised timetable',
  path: 'sources/revised.md',
  passage: 'Friday departure from the west quay.',
};

const inspect = (path, line) =>
  '/inspect?' + new URLSearchParams({ vault, note: path, ...(line && { line }) });

// Only return the expected relative route after checking the actual destination.
function destination(page, origin, route) {
  assert.equal(page.url(), origin + route);
  return route;
}

export function checkSource(href, path) {
  assert(href, 'missing source link');
  assert.equal(href, inspect(path), 'wrong source link');
}

async function evidence(page, origin, panel, decision, step, stage) {
  step(stage + '_link');
  const sources = panel
    .getByRole('region', { name: 'Evidence' })
    .getByRole('list', { name: 'Sources' });
  // The link starts as a title until the outgoing citations resolve to paths.
  await sources.locator('a[href*="note=sources%2F"]').waitFor();
  step(stage + '_target');
  assert.equal(await sources.getByRole('listitem').count(), 1);
  const link = sources.getByRole('link');
  checkSource(await link.getAttribute('href'), decision.path);
  assert(
    await sources
      .getByRole('link', { name: 'Open source ' + decision.source, exact: true })
      .isVisible(),
  );
  step(stage + '_passage');
  await link.click();
  await page.getByRole('heading', { level: 2, name: decision.source, exact: true }).waitFor();
  await page
    .getByRole('region', { name: 'Text of the note' })
    .getByText(decision.passage, { exact: true })
    .waitFor();
  return destination(page, origin, inspect(decision.path));
}

export function correctionJourney(exec, home, step) {
  // Only the immutable inputs are files. Both decisions use the installed CLI.
  function append(decision, prior) {
    const dir = join(home, 'exograph/vaults', vault);
    mkdirSync(join(dir, 'sources'), { recursive: true });
    writeFileSync(
      join(dir, decision.path),
      `---\ntitle: ${decision.source}\ntype: source\n---\n# ${decision.source}\n\n${decision.passage}\n`,
      { flag: 'wx' },
    );
    const args = {
      vault,
      note,
      ...(prior ? { expected_checksum: prior.checksum } : { title }),
      observations: [
        {
          category: prior ? 'supersedes' : 'decision',
          text: decision.text + (prior ? ` [[${title}#^${prior.id}]]` : ''),
          provenance: 'stated',
          date: decision.date,
          sources: [{ title: decision.source }],
        },
      ],
    };
    const result = JSON.parse(
      exec(['call', '--as', 'person:alice', 'note_append', JSON.stringify(args)]),
    );
    assert.equal(result.note, note);
    assert.equal(result.written.length, 1);
    assert(!result.unresolved?.length);
    const id = result.written[0].line_id;
    assert.match(id, /^[a-f0-9]{12}$/);
    assert.match(result.checksum, /^sha256:[a-f0-9]{64}$/);
    return { id, checksum: result.checksum };
  }

  step('decision');
  const first = append(original);
  const targets = {};
  let replacement;
  return {
    replace() {
      step('correction');
      replacement = append(revised, first);
      assert.notEqual(first.id, replacement.id);
    },
    async visit(page, origin) {
      const focus = page.getByRole('region', { name: 'Decision focus' });
      const panel = page.getByRole('complementary', { name: 'Why this line' });
      if (!replacement) {
        step('bookmark');
        const atlas = '/atlas?' + new URLSearchParams({ vault, note });
        await page.goto(origin + atlas);
        await page
          .getByRole('listbox', { name: 'Lines of ' + title })
          .getByRole('option', { name: original.text })
          .click();
        await focus.getByText(original.text, { exact: true }).waitFor();
        targets.atlas = destination(page, origin, atlas + '&line=' + first.id);
        return;
      }

      step('historical_atlas');
      await page.goto(origin + targets.atlas);
      await focus.getByText(original.text, { exact: true }).waitFor();
      await focus.getByText('Replaced by', { exact: true }).waitFor();
      await focus.getByText(revised.text, { exact: true }).waitFor();
      // The right words in the wrong order would give the opposite instruction.
      const [before, after] = (await focus.innerText()).split('Replaced by');
      assert(before.includes(original.text) && before.includes(original.source));
      assert(after.includes(revised.text) && after.includes(revised.source));
      await page
        .getByRole('option', { selected: true, name: original.text })
        .locator('[data-mark="superseded"]')
        .waitFor();
      await focus.getByRole('button', { name: revised.source, exact: true }).click();
      await focus.getByText(revised.passage).waitFor();
      destination(page, origin, targets.atlas);

      step('historical_line');
      await page.getByRole('button', { name: 'Open in Inspector' }).click();
      await page.getByRole('heading', { level: 1, name: 'Inspector', exact: true }).waitFor();
      await page.getByRole('option', { name: original.text }).click();
      await panel.getByRole('blockquote').getByText(original.text, { exact: true }).waitFor();
      await panel
        .locator('[data-standing="replaced"]')
        .filter({ hasText: 'Replaced on ' + revised.date })
        .waitFor();
      targets.original = destination(page, origin, inspect(note, first.id));
      targets.original_source = await evidence(
        page,
        origin,
        panel,
        original,
        step,
        'original_source',
      );

      step('follow_replacement');
      await page.goBack();
      const link = panel.getByRole('link', { name: 'Open the line that replaced it' });
      assert.equal(await link.getAttribute('href'), inspect(note, replacement.id));
      destination(page, origin, targets.original);
      await link.click();
      await panel.getByRole('blockquote').filter({ hasText: revised.text }).waitFor();
      await panel
        .locator('[data-standing="current"]')
        .filter({ hasText: 'Current since ' + revised.date })
        .waitFor();
      targets.current = destination(page, origin, inspect(note, replacement.id));
      targets.current_source = await evidence(page, origin, panel, revised, step, 'current_source');
      return targets;
    },
  };
}
