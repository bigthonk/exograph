import { act, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { Mentions } from './mentions';
import { Structure } from './Structure';

describe('Code Map Structure scaling (issue 1552)', () => {
  afterEach(() => {
    document.documentElement.style.fontSize = '';
    vi.restoreAllMocks();
  });

  it('keeps mentions pagination moving after a live root font-size change and truncates Unicode safely', async () => {
    const user = userEvent.setup();
    vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockReturnValue({
      width: 400,
      height: 455,
      top: 0,
      left: 0,
      right: 400,
      bottom: 455,
      x: 0,
      y: 0,
      toJSON: () => ({}),
    });

    const notes = Array.from({ length: 13 }, (_, i) => ({
      vault: 'org',
      note: i === 0 ? 'abc🚀de.md' : `m${String(i).padStart(2, '0')}.md`,
      line_id: `L${String(i)}`,
      checksum: 'c',
    }));

    document.documentElement.style.fontSize = '24px';
    render(
      <MemoryRouter>
        <Mentions.Provider
          value={{
            repo: 'acme',
            notes,
            keys: new Set(notes.map((n) => `${n.vault}:${n.note}`)),
            partial: false,
          }}
        >
          <Structure items={[]} repo="acme" anchors={[]} partial={false} open={() => {}} />
        </Mentions.Provider>
      </MemoryRouter>,
    );

    // At 400px width and 24px root, abc🚀de.md is truncated without splitting the surrogate pair.
    const svgTexts = [...document.querySelectorAll('svg text')].map((el) => el.textContent);
    for (const t of svgTexts) {
      expect(() => encodeURIComponent(t)).not.toThrow();
    }
    expect(svgTexts.some((t) => t.startsWith('abc'))).toBe(true);

    // At height=455 and 24px root, per=6 -> advance to page index 2 (13th mention).
    const nextBtn = screen.getByRole('button', { name: /Next/ });
    await user.click(nextBtn);
    await user.click(nextBtn);
    expect(document.body.textContent).toContain('m12');

    // Restore 16px root: per grows to 10 (start resets to 0). Clicking Next must advance to page 1.
    await act(async () => {
      document.documentElement.style.fontSize = '16px';
      await Promise.resolve();
    });
    expect(document.body.textContent).toContain('m01');
    await user.click(screen.getByRole('button', { name: /Next/ }));
    expect(document.body.textContent).toContain('m10');
    expect(document.body.textContent).toContain('m12');
  });
});
