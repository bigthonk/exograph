import { describe, expect, it } from 'vitest';

import { topicsOf, wordsOf, writtenIn } from './words';

const terms = (text: string) => wordsOf(text).map((word) => word.term);

describe('the words that can name a topic', () => {
  it.each([
    ['The refunds are too slow', ['refund', 'slow']],
    ['Deliveries and boxes', ['delivery', 'box']],
    ['Boxes of a box, caches of a cache', ['box', 'box', 'cach', 'cach']],
    ['A cookie, two cookies, ties and a tie', ['cooky', 'cooky', 'ty', 'ty']],
    ['Class status analysis', ['class', 'status', 'analysis']],
    // Numbers, dates, hashes and ticket ids are not words; one digit in a name is.
    ['Build 4123 of 2026-03-01 at a1b2c3d4, PR123, 3rd', ['build']],
    ['S3 and k8s and OAuth2', ['s3', 'k8s', 'oauth2']],
    ['CI is red, no ui here', ['ci', 'red']],
    ['Größe der Äpfel', ['größe', 'der', 'äpfel']],
  ])('%s', (text, expected) => {
    expect(terms(text)).toEqual(expected);
  });

  it('leaves out anchors, addresses, names after @ and pointers to a line', () => {
    expect(
      terms(
        'Handler code://example.test/acme/shop/src/pay.rs#Pay@4f2a9c0d1e5b see https://example.test/pay mail a@example.test ask @noor replaces [[Payment note#^0ca6a6b41913]]',
      ),
    ).toEqual(['handler', 'mail']);
  });

  it('reads a wiki link as the words it shows', () => {
    expect(terms('See [[Frost plan]] and [[Budget 2026|spending]]')).toEqual([
      'frost',
      'plan',
      'spending',
    ]);
  });

  it('joins only words next to each other', () => {
    expect([...topicsOf(wordsOf('Refund limit. Courier of the price-list'))]).toEqual([
      'refund',
      'limit',
      'refund limit',
      'courier',
      'price',
      'list',
      'price list',
    ]);
  });

  it('finds how a topic is written', () => {
    const words = wordsOf('Refund limits: a refund limit');
    expect(writtenIn('refund limit', words)).toEqual(['Refund limits', 'refund limit']);
    expect(writtenIn('refund', words)).toEqual(['Refund', 'refund']);
  });
});
