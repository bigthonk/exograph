import { chmodSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { run, setMode, startUis } from './exograph.ts';

// An `exograph` that serves nothing and issues a credential to alice alone.
const FAKE = `#!/bin/sh
case "$1 $6" in
  serve*) echo $$ > "$(dirname "$0")/pid"
    echo 'ready over HTTP at http://127.0.0.1:1/mcp' >&2
    exec sleep 60 ;;
  'credential person:alice') echo '{"token":"t"}' ;;
  *) exit 1 ;;
esac
`;

describe('the hosted server', () => {
  let dir = '';
  beforeEach(() => {
    dir = mkdtempSync(join(tmpdir(), 'exograph-fake-'));
  });
  afterEach(() => {
    vi.unstubAllEnvs();
    setMode('local');
    rmSync(dir, { recursive: true, force: true });
  });

  it('is stopped when a credential cannot be issued', async () => {
    writeFileSync(join(dir, 'exograph'), FAKE);
    chmodSync(join(dir, 'exograph'), 0o755);
    vi.stubEnv('EXOGRAPH_BIN', join(dir, 'exograph'));
    setMode('hosted');
    const servers = startUis(dir, ['person:alice', 'person:bob']);
    await expect(servers).rejects.toThrow('credential issue');
    const pid = Number(readFileSync(join(dir, 'pid'), 'utf8'));
    expect(pid).toBeGreaterThan(0);
    expect(() => process.kill(pid, 0)).toThrow('ESRCH');
  });

  it('does not wait for a command that hangs and ignores SIGTERM', { timeout: 20_000 }, () => {
    writeFileSync(join(dir, 'exograph'), "#!/bin/sh\ntrap '' TERM\nexec sleep 60\n");
    chmodSync(join(dir, 'exograph'), 0o755);
    vi.stubEnv('EXOGRAPH_BIN', join(dir, 'exograph'));
    expect(() => run(['credential', 'issue'], 500)).toThrow('ETIMEDOUT');
  });
});
