import { render, screen } from '@testing-library/react';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';

import { Page } from './Page';

/** A container with a focused field, as a dialog or the trace drawer holds focus. */
function focusedIn(attributes: Record<string, string>): HTMLInputElement {
  const container = document.createElement('div');
  for (const [name, value] of Object.entries(attributes)) container.setAttribute(name, value);
  const field = document.createElement('input');
  field.setAttribute('aria-label', 'Search commands');
  container.append(field);
  document.body.append(container);
  field.focus();
  return field;
}

function heading(name: string) {
  return screen.getByRole('heading', { name, level: 1 });
}

describe('a view heading', () => {
  beforeAll(() => {
    // The first view, on load, does not take focus; every later one does.
    render(<Page title="Atlas">first</Page>).unmount();
  });

  afterEach(() => {
    document.body.replaceChildren();
  });

  it('takes focus after a route change', () => {
    render(<Page title="Search">second</Page>);
    expect(heading('Search')).toHaveFocus();
  });

  // First in the file to press a key: a key pressed once counts from then on.
  it('asks for no ring until a key has been pressed', () => {
    const focus = vi.spyOn(HTMLElement.prototype, 'focus');
    try {
      const welcome = render(<Page title="Welcome">second</Page>);
      expect(heading('Welcome')).toHaveFocus();
      expect(focus).toHaveBeenLastCalledWith({ focusVisible: false });
      welcome.unmount();
      document.body.dispatchEvent(new KeyboardEvent('keydown', { key: 'g', bubbles: true }));
      render(<Page title="Status">third</Page>);
      expect(heading('Status')).toHaveFocus();
      expect(focus).toHaveBeenLastCalledWith(undefined);
    } finally {
      focus.mockRestore();
    }
  });

  it('leaves focus in an open modal dialog, such as the palette', () => {
    const field = focusedIn({ role: 'dialog', 'aria-modal': 'true' });
    render(<Page title="Activity">third</Page>);
    expect(field).toHaveFocus();
    expect(heading('Activity')).not.toHaveFocus();
  });

  it('does not take focus while a modal dialog is open, even with focus outside it', () => {
    const modal = document.createElement('div');
    modal.setAttribute('role', 'dialog');
    modal.setAttribute('aria-modal', 'true');
    document.body.append(modal);
    const outside = focusedIn({});
    render(<Page title="Review">fourth</Page>);
    expect(outside).toHaveFocus();
  });

  it('leaves focus in a dialog that is not modal', () => {
    const field = focusedIn({ role: 'dialog' });
    render(<Page title="Status">fifth</Page>);
    expect(field).toHaveFocus();
    expect(heading('Status')).not.toHaveFocus();
  });

  it('takes focus from a control outside any overlay', () => {
    const field = focusedIn({});
    render(<Page title="Inspector">sixth</Page>);
    expect(field).not.toHaveFocus();
    expect(heading('Inspector')).toHaveFocus();
  });
});
