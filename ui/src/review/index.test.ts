import { describe, expect, it } from 'vitest';

import { review } from '.';

describe('the review feature', () => {
  it('offers a queue in the palette when what was typed names it', () => {
    const ids = (q: string) => (review.commandsFor?.(q) ?? []).map((c) => c.id);
    expect(ids('drift')).toEqual(['review.drift']);
    expect(ids('hunch')).toEqual(['review.inferences']);
    expect(ids('inbox')).toEqual(['review.defects', 'review.drift', 'review.inferences']);
    expect(ids('d')).toEqual([]);
    expect(review.commands?.map((c) => c.id)).toEqual(['review.open']);
  });

  it('lists its keys in the keyboard map', () => {
    expect(review.keys?.map((k) => k.keys.join(' '))).toEqual(['j', 'k', 'Enter']);
  });
});
