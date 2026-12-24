import { afterEach, expect, it, vi } from 'vitest';

import { clearToken, storeToken } from '../api/token';
import { offerLocalToken, receiveLocalToken } from './local-tab';

const token = `exgui_${'a'.repeat(64)}`;

function noteLink() {
  storeToken(token);
  const link = document.createElement('a');
  link.href = '/atlas#bookmark=one';
  link.addEventListener('click', (event) => {
    offerLocalToken(event);
    event.preventDefault();
  });
  return link;
}

function follow(link: HTMLAnchorElement) {
  link.dispatchEvent(new MouseEvent('click', { ctrlKey: true, cancelable: true }));
  return link.href;
}

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  history.replaceState(null, '', '/');
});

it('restores the original link when two clicks precede the first timer', () => {
  vi.useFakeTimers();
  const link = noteLink();
  const original = link.href;
  const first = follow(link);
  const second = follow(link);
  vi.runAllTimers();
  expect(link.href).toBe(original);
  expect(first).not.toBe(second);
  for (const href of [first, second]) {
    expect(href.split('&exograph-tab=')).toEqual([original, expect.any(String)]);
  }
});

it('only answers one of two simultaneous requests for the same temporary address', async () => {
  const address = follow(noteLink());
  // Both new tabs start empty, and the source still has its token when it
  // receives their messages on the next turn of the event loop.
  clearToken();
  const requests = [1, 2].map(() => {
    history.replaceState(null, '', address);
    const pending = receiveLocalToken();
    if (!pending) throw new Error('The tab did not request the local token');
    expect(location.hash).toBe('#bookmark=one');
    return pending;
  });
  storeToken(token);
  expect((await Promise.all(requests)).filter(Boolean)).toEqual([token]);
});

it('refuses an unused address after ten seconds even if the closing timer was delayed', async () => {
  vi.useFakeTimers({ toFake: ['Date'] });
  const address = follow(noteLink());
  vi.setSystemTime(Date.now() + 10_001);
  clearToken();
  history.replaceState(null, '', address);
  const pending = receiveLocalToken();
  if (!pending) throw new Error('The tab did not request the local token');
  storeToken(token);
  expect(await pending).toBeNull();
});
