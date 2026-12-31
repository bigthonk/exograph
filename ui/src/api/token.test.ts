import { describe, expect, it, vi } from 'vitest';

import { captureTokenFromLocation, clearToken, readToken, storeToken } from './token';

function at(href: string) {
  const url = new URL(href);
  const location = { hash: url.hash, pathname: url.pathname, search: url.search } as Location;
  const replaceState = vi.fn();
  const history = { state: null, replaceState } as unknown as History;
  return { location, history, replaceState };
}

describe('the tab token', () => {
  it('moves #token= from the address bar into session storage', () => {
    const { location, history, replaceState } = at(
      'http://127.0.0.1:4747/status?x=1#token=exgui_abc',
    );
    expect(captureTokenFromLocation(location, history)).toBe('exgui_abc');
    expect(readToken()).toBe('exgui_abc');
    expect(replaceState).toHaveBeenCalledWith(null, '', '/status?x=1');
  });

  it('keeps the rest of the fragment', () => {
    const { location, history, replaceState } = at('http://localhost/#token=t1&view=map');
    captureTokenFromLocation(location, history);
    expect(replaceState).toHaveBeenCalledWith(null, '', '/#view=map');
  });

  it('leaves the address alone when it carries no token', () => {
    const { location, history, replaceState } = at('http://localhost/search#results');
    expect(captureTokenFromLocation(location, history)).toBeNull();
    expect(replaceState).not.toHaveBeenCalled();
    expect(readToken()).toBeNull();
  });

  it('scrubs a declined session link without replacing the current token', () => {
    storeToken('original');
    const { location, history, replaceState } = at('http://localhost/#token=next&view=map');
    expect(
      captureTokenFromLocation(location, history, window.sessionStorage, () => false),
    ).toBeNull();
    expect(readToken()).toBe('original');
    expect(replaceState).toHaveBeenCalledWith(null, '', '/#view=map');
  });

  it('stores, reads and forgets', () => {
    storeToken('  exg_1  ');
    expect(readToken()).toBe('exg_1');
    clearToken();
    expect(readToken()).toBeNull();
  });
});
