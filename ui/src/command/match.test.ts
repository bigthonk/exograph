import { describe, expect, it } from 'vitest';

import { WHOLE_MATCH, rank, rankScored, score } from './match';
import type { Command } from './types';

const command = (title: string, keywords?: string[]): Command => ({
  id: title,
  title,
  group: 'Go to',
  ...(keywords ? { keywords } : {}),
  run: () => undefined,
});

describe('palette matching', () => {
  it('matches subsequences and refuses the rest', () => {
    expect(score('atl', 'Open Atlas')).not.toBeNull();
    expect(score('oas', 'Open Atlas')).not.toBeNull();
    expect(score('zz', 'Open Atlas')).toBeNull();
  });

  it('ranks exact, then prefix, then substring, then scattered', () => {
    const exact = score('status', 'status') ?? 0;
    const prefix = score('stat', 'status page') ?? 0;
    const substring = score('tus', 'status') ?? 0;
    const scattered = score('sts', 'status') ?? 0;
    expect(exact).toBeGreaterThan(prefix);
    expect(prefix).toBeGreaterThan(substring);
    expect(substring).toBeGreaterThan(scattered);
  });

  it('finds commands by keyword and keeps ties in order', () => {
    const commands = [
      command('Open Atlas'),
      command('Use the dark theme', ['night']),
      command('Open Search'),
    ];
    expect(rank(commands, 'night').map((c) => c.title)).toEqual(['Use the dark theme']);
    expect(rank(commands, 'open').map((c) => c.title)).toEqual(['Open Atlas', 'Open Search']);
    expect(rank(commands, '')).toEqual(commands);
  });
});

describe('palette ordering', () => {
  it('puts whole matches before scattered ones', () => {
    const ranked = rankScored([command('Use the dark theme'), command('Status')], 'st');
    expect(ranked[0]?.command.title).toBe('Status');
    expect(ranked[0]?.score).toBeGreaterThanOrEqual(WHOLE_MATCH);
    expect(ranked[1]?.score).toBeLessThan(WHOLE_MATCH);
  });
});
