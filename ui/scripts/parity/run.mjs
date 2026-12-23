// Runs a program to its end, and ends everything it started if it is stopped before.

import { spawn } from 'node:child_process';
import { constants } from 'node:os';

export const SIGNALS = /** @type {const} */ (['SIGINT', 'SIGTERM', 'SIGHUP']);
/** How long a program that is stopped may take to end what it started itself. */
const GRACE = 10_000;

/**
 * Runs a program in a process group of its own. At its time limit, and when this process
 * is interrupted, the whole group is stopped, the program and all it started: first by
 * SIGINT, on which Playwright closes its browsers, which are in groups of their own; then
 * what is left by SIGKILL. An interruption then ends this process as a shell would say it,
 * with 128 and the signal's number, and so through its `exit` listeners.
 * @param {string} program @param {string[]} args
 * @param {{ timeout?: number, cwd?: string, env?: NodeJS.ProcessEnv, out?: number, err?: number }} options
 *   `out` and `err` are open files for what it says, which `stdout` and `stderr` then lack
 * @returns {Promise<{ status: number | null, stdout: string | null, stderr: string, error?: Error & { code?: string } }>}
 *   no `stdout` for a program that could not be started
 */
export function runGroup(program, args, { timeout, cwd, env, out, err }) {
  return new Promise((resolve) => {
    const child = spawn(program, args, {
      cwd,
      env,
      detached: true,
      stdio: ['ignore', out ?? 'pipe', err ?? 'pipe'],
    });
    /** @type {(Error & { code?: string }) | undefined} */
    let error;
    /** @type {NodeJS.Signals | undefined} */
    let interruption;
    /** @type {NodeJS.Timeout | undefined} */
    let grace;
    let [stdout, stderr] = ['', ''];
    /** @param {NodeJS.Signals} signal */
    const send = (signal) => {
      try {
        if (child.pid !== undefined) process.kill(-child.pid, signal);
      } catch {
        // Nothing of it is left.
      }
    };
    const stop = () => {
      // Asked again, it does not wait.
      if (grace) return void send('SIGKILL');
      send('SIGINT');
      grace = setTimeout(() => send('SIGKILL'), GRACE);
    };
    const late = () => {
      error = Object.assign(new Error(`stopped after ${timeout} ms`), { code: 'ETIMEDOUT' });
      stop();
    };
    const timer = timeout === undefined ? undefined : setTimeout(late, timeout);
    /** @param {NodeJS.Signals} signal */
    const interrupted = (signal) => {
      interruption = signal;
      stop();
    };
    for (const signal of SIGNALS) process.on(signal, interrupted);
    /** @param {Awaited<ReturnType<typeof runGroup>>} done */
    const end = (done) => {
      clearTimeout(timer);
      clearTimeout(grace);
      if (grace) send('SIGKILL');
      for (const signal of SIGNALS) process.off(signal, interrupted);
      if (interruption) process.exit(128 + constants.signals[interruption]);
      else resolve(done);
    };
    child.stdout?.setEncoding('utf8').on('data', (text) => (stdout += text));
    child.stderr?.setEncoding('utf8').on('data', (text) => (stderr += text));
    child.on('error', (cause) => end({ status: null, stdout: null, stderr, error: cause }));
    child.on('close', (status) => end({ status, stdout, stderr, ...(error && { error }) }));
  });
}
