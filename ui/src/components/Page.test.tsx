import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { Page } from './Page';

describe('a view heading', () => {
  it('takes focus after the first view, and leaves an open dialog focused', () => {
    const first = render(<Page title="Atlas">first</Page>);
    first.unmount();

    const second = render(<Page title="Search">second</Page>);
    expect(screen.getByRole('heading', { name: 'Search', level: 1 })).toHaveFocus();
    second.unmount();

    const dialog = document.createElement('div');
    dialog.setAttribute('role', 'dialog');
    const field = document.createElement('input');
    field.setAttribute('aria-label', 'Search commands');
    dialog.append(field);
    document.body.append(dialog);
    field.focus();

    render(<Page title="Activity">third</Page>);
    expect(field).toHaveFocus();
    expect(screen.getByRole('heading', { name: 'Activity', level: 1 })).not.toHaveFocus();
    dialog.remove();
  });
});
