import { act, cleanup, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { StrictMode } from 'react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import * as movie from '../export';
import { fictionalProject } from '../fixture';
import type { MovieOptions, MovieResult } from '../types';
import { MovieDemo } from './MovieDemo';

const video: MovieResult = {
  kind: 'video',
  blob: new Blob(['movie']),
  fileName: 'graph-timelapse.webm',
  width: 1280,
  height: 720,
  durationMs: 30_000,
  pictures: 900,
  description: 'Silent video, 30 seconds.',
};

/** The exports under way: how each was asked for, and how to end it. */
let asked: Array<{ options: MovieOptions; done: (result: MovieResult) => void }>;
const revoked = vi.fn();

beforeEach(() => {
  asked = [];
  revoked.mockReset();
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(null);
  Object.assign(URL, { createObjectURL: () => 'blob:movie', revokeObjectURL: revoked });
  vi.spyOn(movie, 'exportMovie').mockImplementation(
    (_input, options = {}) =>
      new Promise((done, failed) => {
        options.signal?.addEventListener('abort', () => {
          failed(options.signal?.reason as Error);
        });
        asked.push({ options, done });
      }),
  );
});

afterEach(() => {
  // The page lets its file go before the stand-ins do. jsdom has neither of the two.
  cleanup();
  for (const name of ['createObjectURL', 'revokeObjectURL']) Reflect.deleteProperty(URL, name);
});

const show = () =>
  render(
    <StrictMode>
      <MovieDemo input={fictionalProject()} />
    </StrictMode>,
  );

it('makes, cancels and offers the file by keyboard, and moves the focus along', async () => {
  const user = userEvent.setup();
  const view = show();
  screen.getByRole('button', { name: 'Make the video' }).focus();
  await user.keyboard('{Enter}');
  const cancel = await screen.findByRole('button', { name: 'Cancel' });
  expect(cancel).toHaveFocus();
  expect(screen.getByRole('progressbar', { name: 'Making the file' })).toBeInTheDocument();
  await user.keyboard('{Enter}');
  expect(await screen.findByText('Cancelled. Nothing was kept.')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Make the video' })).toHaveFocus();

  await user.keyboard('{Enter}');
  await waitFor(() => expect(asked).toHaveLength(2));
  asked[1]?.done(video);
  const save = await screen.findByRole('link', { name: 'Save graph-timelapse.webm' });
  expect(save).toHaveFocus();
  expect(save).toHaveAttribute('download', 'graph-timelapse.webm');
  const player = screen.getByLabelText('Silent video, 30 seconds.');
  expect(player).not.toHaveAttribute('autoplay');
  expect(revoked).not.toHaveBeenCalled();
  view.unmount();
  expect(revoked).toHaveBeenCalledWith('blob:movie');
});

it('stops the export when the page is left', async () => {
  const user = userEvent.setup();
  const view = show();
  await user.click(screen.getByRole('button', { name: 'Make the video' }));
  expect(asked[0]?.options.signal?.aborted).toBe(false);
  view.unmount();
  expect(asked[0]?.options.signal?.aborted).toBe(true);
});

it('leaves the focus alone when it opens', () => {
  show();
  expect(document.body).toHaveFocus();
});

it('runs one export when two are asked for at once', async () => {
  show();
  const buttons = ['Make the video', 'Make a picture'].map((name) =>
    screen.getByRole('button', { name }),
  );
  act(() => {
    for (const button of buttons) button.click();
  });
  expect(asked.map((a) => a.options.signal?.aborted)).toEqual([true, false]);
  asked[1]?.done(video);
  expect(await screen.findByText('The video is ready.')).toBeInTheDocument();
});

it.each([
  ['reduce', false, 'reduced'],
  ['full', true, 'full'],
  [undefined, true, 'reduced'],
  [undefined, false, 'full'],
])('with motion %s in the app and %s in the system, is %s', async (app, system, motion) => {
  vi.spyOn(window, 'matchMedia').mockReturnValue({ matches: system } as MediaQueryList);
  if (app !== undefined) document.documentElement.dataset['motion'] = app;
  try {
    const user = userEvent.setup();
    show();
    await user.click(screen.getByRole('button', { name: 'Make the video' }));
    expect(asked[0]?.options.motion).toBe(motion);
  } finally {
    delete document.documentElement.dataset['motion'];
  }
});
