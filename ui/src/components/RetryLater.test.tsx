import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';

import { ApiError } from '../api/client';
import { ServerError } from './RetryLater';

const REFUSAL = "internal: the server's config cannot be read";
const LOG = 'The reason is in the server’s log.';

describe('a 503 in a view', () => {
  it.each([
    { message: `${REFUSAL}: exograph.toml: TOML parse error at line 30, column 1`, log: false },
    { message: REFUSAL, log: true },
  ])('names the config the server cannot read: $message', async ({ message, log }) => {
    const retry = vi.fn();
    render(<ServerError error={new ApiError(503, 'internal', message)} onRetry={retry} />);
    const alert = screen.getByRole('alert');
    expect(alert).toHaveTextContent('The server cannot read its exograph.toml');
    expect(alert).toHaveTextContent(message);
    expect(alert).toHaveTextContent('Once the file is corrected, try again.');
    expect(alert.textContent.includes(LOG)).toBe(log);
    expect(alert).not.toHaveTextContent(/busy|in a moment/);
    await userEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(retry).toHaveBeenCalledOnce();
  });

  it('still says that a busy server is busy', () => {
    const busy = new ApiError(503, 'refused', 'refused: the server has 64 API sessions open');
    render(<ServerError error={busy} onRetry={vi.fn()} />);
    const alert = screen.getByRole('alert');
    expect(alert).toHaveTextContent('The server is busy');
    expect(alert).toHaveTextContent('Try again in a moment.');
    expect(alert).not.toHaveTextContent(/exograph\.toml|corrected/);
  });
});
