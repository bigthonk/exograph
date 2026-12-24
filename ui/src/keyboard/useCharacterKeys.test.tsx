import { act, render } from '@testing-library/react';
import { startTransition, useLayoutEffect, useState } from 'react';
import { expect, it } from 'vitest';

import { KeyboardContext, type KeyboardValue } from './context';
import { useCharacterKeys } from './useCharacterKeys';

const KEYS: KeyboardValue = {
  characterKeys: true,
  setCharacterKeys: () => undefined,
  overlayOpen: false,
  openKeyboardMap: () => undefined,
};
const press = (key: string) => window.dispatchEvent(new KeyboardEvent('keydown', { key }));

it('acts on what is shown, from the moment it is shown', () => {
  const acted: number[] = [];
  let show: (n: number) => void = () => undefined;
  function View() {
    const [n, setN] = useState(1);
    show = setN;
    useCharacterKeys({ c: () => acted.push(n) });
    // The next key, before React has run the effects that follow the paint.
    useLayoutEffect(() => {
      if (n > 1) press('c');
    }, [n]);
    return n;
  }
  const { container } = render(<View />, {
    wrapper: ({ children }) => <KeyboardContext value={KEYS}>{children}</KeyboardContext>,
  });
  act(() => {
    startTransition(() => {
      show(2);
    });
  });
  expect(container).toHaveTextContent('2');
  expect(acted).toEqual([2]);
});
