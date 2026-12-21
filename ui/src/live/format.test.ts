// The drawer's colours by agent (design spec 8.6): kept for the drawer's life.

import { describe, expect, it } from 'vitest';

import { finishedCall } from './fixture';
import { agentTones } from './format';

const by = (seq: number, chain: string[]) => finishedCall({ seq, tool: 'search', chain });

describe('the colours by agent', () => {
  it('gives a person the human tone and agents the two AI tones in turn', () => {
    const tones = agentTones(new Map(), [
      by(1, ['person:ada', 'agent:cursor-ada']),
      by(2, ['person:ada']),
      by(3, ['person:ada', 'agent:claude-ada']),
      by(4, ['person:ada', 'agent:cursor-ada']),
    ]);
    expect([...tones]).toEqual([
      ['cursor-ada', 'ai'],
      ['ada', 'human'],
      ['claude-ada', 'accent'],
    ]);
  });

  it('keeps an agent’s colour once its steps are gone, and hands the next one the other', () => {
    const first = agentTones(new Map(), [by(1, ['person:ada', 'agent:cursor-ada'])]);
    // cursor-ada's steps were pruned; claude-ada still gets the other tone, not cursor's.
    const later = agentTones(first, [by(2, ['person:ada', 'agent:claude-ada'])]);
    expect(later.get('cursor-ada')).toBe('ai');
    expect(later.get('claude-ada')).toBe('accent');
    // No one new: the same map, so the drawer does not render again for it.
    expect(agentTones(later, [by(3, ['person:ada', 'agent:claude-ada'])])).toBe(later);
  });
});
