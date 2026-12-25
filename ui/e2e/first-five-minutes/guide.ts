// The published quickstart as data (site/start/index.html): its commands and prompts, run
// and compared as the page prints them, and the clean profile they are run in.

import { execFileSync } from 'node:child_process';
import { mkdirSync, mkdtempSync, readFileSync, realpathSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

import { REPO, StdioAgent, binary } from '../support/exograph.ts';

const page = readFileSync(join(REPO, 'site', 'start', 'index.html'), 'utf8');

/** The text of every match of `tag`, as a reader sees and copies it. */
function texts(tag: RegExp): string[] {
  return [...page.matchAll(tag)].map(([, inner = '']) =>
    inner
      .replace(/<[^>]+>/g, '')
      .replaceAll('&lt;', '<')
      .replaceAll('&gt;', '>')
      .replaceAll('&amp;', '&')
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
  get) [ -f "$HOME/registration" ] || { echo "No MCP server named $3" >&2; exit 1; }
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
    mkdirSync(bin);
    mkdirSync(join(this.home, 'tmp'));
    writeFileSync(join(bin, 'claude'), CLAUDE, { mode: 0o700 });
  }

  /** Runs a command of the guide as it is printed, and gives what it wrote to the terminal. */
  type(line: string): string {
    return execFileSync('/bin/sh', ['-c', `exec 2>&1; ${line}`], {
      cwd: this.home,
      encoding: 'utf8',
      timeout: 60_000,
      env: {
        HOME: this.home,
        TMPDIR: join(this.home, 'tmp'),
        PATH: `${join(this.home, 'bin')}:/usr/bin:/bin`,
        exo: realpathSync(binary()),
        sample: this.sample,
      },
    });
  }

  /** What `init` registered: the arguments after `claude mcp add … exograph --`. */
  registered(): string[] {
    const args = readFileSync(join(this.home, 'registration'), 'utf8').trimEnd().split('\n');
    return args.slice(args.indexOf('--') + 1);
  }

  /**
   * A new chat: a process of its own, started from the registration as the client would.
   * The model is not there. The journey makes the tool calls the prompts ask for.
   */
  startClient(): Promise<StdioAgent> {
    const [exe, serve, ...rest] = this.registered();
    const [root, as, chain] = ['--root', '--as', '--for'].map(
      (flag) => rest[rest.indexOf(flag) + 1],
    );
    if (exe !== realpathSync(binary()) || serve !== 'serve' || !root || !as || !chain) {
      throw new Error('the registration does not start this build');
    }
    return StdioAgent.start(root, as, chain);
  }

  remove(): void {
    rmSync(this.home, { recursive: true, force: true });
  }
}
