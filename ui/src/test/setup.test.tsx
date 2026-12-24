// What setup.ts adds to the testing library's waits.

import { render, screen } from '@testing-library/react';
import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { expect, it } from 'vitest';

/** Keeps the event loop past the 1 ms of a setTimeout(0) asked for in the same turn. */
async function busy() {
  for (let i = 0; i < 100; i++) await Promise.resolve();
  const until = performance.now() + 5;
  while (performance.now() < until);
}

function Late({ answer }: { answer: Promise<void> }) {
  const [shown, setShown] = useState(false);
  const field = useRef<HTMLInputElement>(null);
  useEffect(() => {
    void answer.then(() => {
      setShown(true);
    });
  }, [answer]);
  useLayoutEffect(() => {
    if (shown) void busy();
  }, [shown]);
  // Nothing here makes React run this early: it is a task of its scheduler.
  useEffect(() => {
    if (shown) field.current?.focus();
  }, [shown]);
  return shown ? <input ref={field} aria-label="Late" /> : null;
}

it('a wait ends once the effects of what it found have run, on a busy machine too', async () => {
  let resolve: () => void = () => undefined;
  const answer = new Promise<void>((done) => {
    resolve = done;
  });
  render(<Late answer={answer} />);
  setTimeout(resolve, 5);
  expect(await screen.findByLabelText('Late')).toHaveFocus();
});
