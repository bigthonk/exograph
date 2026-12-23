// Runs a program to its end, and ends everything it started if it is stopped before.

import { spawn } from 'node:child_process';

const SIGNALS = /** @type {const} */ (['SIGINT', 'SIGTERM', 'SIGHUP']);

/**
 * Runs a program in a process group of its own. At its time limit, and when this process
 * is interrupted, the whole group is ended: the program and all it started.
 * @param {string} program @param {string[]} args
 * @param {{ timeout: number, cwd?: string, env?: NodeJS.ProcessEnv }} options
 * @returns {Promise<{ status: number | null, stdout: string | null, stderr: string, error?: Error & { code?: string } }>}
 *   no `stdout` for a program that could not be started
 */
export function runGroup(program, args, { timeout, cwd, env }) {
  return new Promise((resolve) => {
    const child = spawn(program, args, {
      cwd,
      env,
      detached: true,
      stdio: ['ignore', 'pipe', 'pipe'],
    });
    /** @type {(Error & { code?: string }) | undefined} */
    let error;
    let [stdout, stderr] = ['', ''];
    const end = () => {
      try {
        if (child.pid !== undefined) process.kill(-child.pid, 'SIGKILL');
      } catch {
        // Nothing of it is left.
      }
    };
    const timer = setTimeout(() => {
      error = Object.assign(new Error(`stopped after ${timeout} ms`), { code: 'ETIMEDOUT' });
      end();
    }, timeout);
    /** @param {NodeJS.Signals} signal */
    const interrupted = (signal) => {
      end();
      forget();
      // With no listener left, the signal does to this process what it does by default.
      process.kill(process.pid, signal);
    };
    const forget = () => {
      clearTimeout(timer);
      for (const signal of SIGNALS) process.off(signal, interrupted);
    };
    for (const signal of SIGNALS) process.on(signal, interrupted);
    child.stdout.setEncoding('utf8').on('data', (text) => (stdout += text));
    child.stderr.setEncoding('utf8').on('data', (text) => (stderr += text));
    child.on('error', (cause) => {
      forget();
      resolve({ status: null, stdout: null, stderr, error: cause });
    });
    child.on('close', (status) => {
      forget();
      resolve({ status, stdout, stderr, ...(error && { error }) });
    });
  });
}
