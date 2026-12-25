// The published quickstart as data (site/start/index.html): its commands and prompts, run
// and compared as the page prints them, and the clean profile they are run in.

import { execFileSync } from 'node:child_process';
import { mkdirSync, mkdtempSync, readFileSync, realpathSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

import { REPO, StdioAgent, binary, type Place } from '../support/exograph.ts';

const page = readFileSync(join(REPO, 'site', 'start', 'index.html'), 'utf8');

/** The text of every match of `tag`, as a reader sees and copies it. */
function texts(tag: RegExp): string[] {
  return [...page.matchAll(tag)].map(([, inner = '']) =>
    inner
      .replace(/<[^>]+>/g, '')
      .replaceAll('&lt;', '<')
      .replaceAll('&gt;', '>')
      .replaceAll('&amp;', '&')
      .replace(/\s+/g, ' ')
      .trim(),
  );
}

const COMMANDS = texts(/<pre><code>(.*?)<\/code><\/pre>/gs);
/** What the guide has the person say, in order: record, correct, ask. */
export const PROMPTS = texts(/<blockquote>(.*?)<\/blockquote>/gs);

/** The one command of the guide that has `part` in it. */
export function command(part: string): string {
  const found = COMMANDS.filter((text) => text.includes(part));
  if (found.length !== 1) {
    throw new Error(`the guide has ${String(found.length)} commands with ${part}`);
  }
  return found[0] ?? '';
}

/**
 * Stands in for Claude Code's command line, which would need an account: it keeps the one
 * registration `exograph init` makes, and answers `claude mcp get` from it.
 */
const CLAUDE = `#!/bin/sh
[ "$1" = mcp ] || exit 64
case "$2" in
  get) [ "$(sed -n 5p "$HOME/registration" 2>/dev/null)" = "\${3:?}" ] ||
         { echo "No MCP server named $3" >&2; exit 1; }
       cat "$HOME/registration" ;;
  add) printf '%s\\n' "$@" > "$HOME/registration" ;;
  *) exit 64 ;;
esac
`;

/** A home folder with nothing in it but the stand-in, and the shell the guide keeps open. */
export class Profile {
  readonly home = realpathSync(mkdtempSync(join(tmpdir(), 'exograph-e2e-profile-')));
  /** The folder of step 2, once the guide has made it. */
  sample = '';

  constructor() {
    const bin = join(this.home, 'bin');
    mkdirSync(join(this.home, 'work'));
    mkdirSync(bin);
    mkdirSync(join(this.home, 'tmp'));
    writeFileSync(join(bin, 'claude'), CLAUDE, { mode: 0o700 });
  }

  /** Where all of it runs: with the profile's own folders, and in one with nothing in it. */
  place(): Required<Place> {
    const env = {
      HOME: this.home,
      TMPDIR: join(this.home, 'tmp'),
      PATH: `${join(this.home, 'bin')}:/usr/bin:/bin`,
      exo: realpathSync(binary()),
      sample: this.sample,
    };
    return { env, cwd: join(this.home, 'work') };
  }

  /** Runs a command of the guide as it is printed, and gives what it wrote to the terminal. */
  type(line: string): string {
    return execFileSync('/bin/sh', ['-c', `exec 2>&1; ${line}`], {
      ...this.place(),
      encoding: 'utf8',
      timeout: 60_000,
    });
  }

  /** The whole of what `init` registered, as Claude Code's command line was given it. */
  registered(): string[] {
    return readFileSync(join(this.home, 'registration'), 'utf8').trimEnd().split('\n');
  }

  /** What it has to be: the name the guide looks up, for every project, on this sample. */
  expected(): string[] {
    return [
      ...['mcp', 'add', '--scope', 'user', 'exograph', '--', realpathSync(binary()), 'serve'],
      ...['--root', this.sample, '--as', 'agent:claude-code', '--for', 'person:alice'],
    ];
  }

  /**
   * A new chat: a process of its own, started from the registration as the client would, in
   * this profile. The model is not there. The journey makes the tool calls the prompts ask for.
   */
  startClient(): Promise<StdioAgent> {
    const all = this.registered();
    const [command = '', ...args] = all.slice(all.indexOf('--') + 1);
    return StdioAgent.launch(command, args, this.place());
  }

  remove(): void {
    rmSync(this.home, { recursive: true, force: true });
  }
}
