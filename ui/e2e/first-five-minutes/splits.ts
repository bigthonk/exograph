// How long each step of a run took, with what it ran on. It is attached to the report as
// splits.json, without the link or the token of a server.

import { execFileSync } from 'node:child_process';
import { arch, platform, release } from 'node:os';

import type { Page, TestInfo } from '@playwright/test';

import { REPO, run } from '../support/exograph.ts';

/** Who does a step: the guide's own command, the program in the assistant's place, or the browser. */
export type By = 'guide command' | 'simulated client' | 'browser';

function git(...args: string[]): string {
  try {
    return execFileSync('git', ['-C', REPO, ...args], { encoding: 'utf8' }).trim();
  } catch {
    return 'unknown';
  }
}

export class Splits {
  private readonly started = performance.now();
  private readonly steps: Array<{ step: string; by: By; ms: number }> = [];

  /** Runs one step and keeps how long it took, also when it fails. */
  async time<T>(step: string, by: By, does: () => Promise<T> | T): Promise<T> {
    const from = performance.now();
    try {
      return await does();
    } finally {
      this.steps.push({ step, by, ms: Math.round(performance.now() - from) });
    }
  }

  async attach(info: TestInfo, page: Page): Promise<void> {
    const changed = git('status', '--porcelain', '--untracked-files=no');
    const { width, height } = page.viewportSize() ?? { width: 0, height: 0 };
    const report = {
      participant: 'none: an automated run, with a program in the assistant’s place',
      platform: `${platform()} ${arch()} ${release().split('-')[0] ?? ''}`.trim(),
      revision: git('rev-parse', 'HEAD') + (changed ? ' with local changes' : ''),
      version: run(['--version']).trim(),
      mode: info.project.name,
      window: `${String(width)}x${String(height)}`,
      steps: this.steps,
      totalMs: Math.round(performance.now() - this.started),
    };
    await info.attach('splits.json', {
      body: JSON.stringify(report, null, 2),
      contentType: 'application/json',
    });
    info.annotations.push({
      type: 'elapsed (first five minutes)',
      description: this.steps.map(({ step, ms }) => `${step} ${String(ms)} ms`).join(', '),
    });
  }
}
