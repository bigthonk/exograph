// What a run found: failures, known defects, and links nobody could judge.
import { readFileSync } from 'node:fs';

const knownDefects = JSON.parse(readFileSync(new URL('known-defects.json', import.meta.url)));

export class Report {
  constructor(base) {
    this.base = base;
    this.failures = new Map();
    this.unverified = [];
    this.notes = [];
    this.counts = {};
  }

  /** `mode` names the window and colours; the same failure in several is told once. */
  fail(check, url, expected, observed, mode) {
    const key = JSON.stringify([check, url, expected, observed]);
    const failure = this.failures.get(key) ?? { check, url, expected, observed, modes: new Set() };
    if (mode) failure.modes.add(mode);
    this.failures.set(key, failure);
  }

  count(what, by = 1) {
    this.counts[what] = (this.counts[what] ?? 0) + by;
  }

  /** The listed defect this failure is, by check, address on the site and what was seen. */
  knownAs(failure, defects = knownDefects) {
    if (!failure.url.startsWith(this.base)) return undefined;
    const path = failure.url.slice(this.base.length);
    return defects.find(
      (d) => d.check === failure.check && d.path === path && d.observed === failure.observed,
    );
  }

  /** The text to print and the exit code. A known defect fails too, unless `allowKnown`. */
  finish({ allowKnown = false, defects = knownDefects } = {}) {
    const lines = [];
    const tell = (label, f) => {
      lines.push(`${label} ${f.check}: ${f.url}`);
      lines.push(`  expected: ${f.expected}`);
      lines.push(`  observed: ${f.observed}`);
      if (f.modes.size) lines.push(`  seen in:  ${[...f.modes].join(', ')}`);
    };
    const all = [...this.failures.values()].map((f) => [f, this.knownAs(f, defects)]);
    const fresh = all.filter(([, known]) => !known);
    const owned = all.filter(([, known]) => known);
    for (const [f] of fresh) tell('FAIL', f);
    for (const [f, known] of owned) tell(`KNOWN DEFECT (issue #${known.issue})`, f);
    for (const { url, reason, from } of this.unverified) {
      lines.push(`UNVERIFIED ${url}`, `  ${reason}; linked from ${from}`);
    }
    const unseen = defects.filter((d) => !owned.some(([, known]) => known === d));
    for (const issue of new Set(unseen.map((d) => d.issue))) {
      lines.push(`note: a defect of issue #${issue} in known-defects.json was not seen here`);
    }
    for (const note of this.notes) lines.push(`note: ${note}`);
    const counted = Object.entries(this.counts).map(([what, n]) => `${n} ${what}`);
    lines.push(`Checked ${this.base}: ${counted.join(', ')}.`);
    const code = fresh.length || (owned.length && !allowKnown) ? 1 : 0;
    lines.push(
      `${code ? 'FAILED' : 'PASSED'}: ${fresh.length} failures, ${owned.length} known defects` +
        `${owned.length && allowKnown ? ' (allowed)' : ''}, ${this.unverified.length} unverified links.`,
    );
    return { text: lines.join('\n'), code };
  }
}
