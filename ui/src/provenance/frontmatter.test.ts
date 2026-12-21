import { describe, expect, it } from 'vitest';

import { frontmatterText, parseFrontmatter } from './frontmatter';

// The cases of the server's own reader (src/vault/frontmatter.rs), so a title here is
// the title the server resolves a pointer by.
const title = (text: string) => frontmatterText(parseFrontmatter(text.split('\n')), 'title');

describe('frontmatter, as the server reads it', () => {
  it('finds the block and how many lines it takes', () => {
    expect(parseFrontmatter(['---', 'a: b', '---', '# x']).lines).toBe(3);
    expect(parseFrontmatter(['\uFEFF---', 'a: b', '...']).lines).toBe(3);
    expect(parseFrontmatter(['---', 'a: b']).lines).toBe(0);
    expect(parseFrontmatter(['# x', '---']).lines).toBe(0);
  });

  it('reads plain scalars, comments and nulls', () => {
    expect(title('---\ntitle: a # comment\n---')).toBe('a');
    expect(title('---\ntitle: C#: the language\n---')).toBe('C#: the language');
    expect(title('---\ntitle: http://example.test/a\n---')).toBe('http://example.test/a');
    expect(title('---\ntitle:\n---')).toBeUndefined();
    expect(title('---\ntitle: ~\n---')).toBeUndefined();
    expect(title('---\ntitle: null\n---')).toBeUndefined();
    expect(title('---\ntitle: # nothing\n---')).toBeUndefined();
    expect(title('---\ntitle: 2026\n---')).toBe('2026');
    expect(title('---\ntitle:Pricing\n---')).toBeUndefined();
    expect(title('---\ntitle: First\ntitle: Last\n---')).toBe('Last');
    expect(title('---\n"title": Quoted key\n---')).toBe('Quoted key');
  });

  it('joins wrapped plain scalars', () => {
    expect(
      title(
        '---\ntitle: A long title that the\n  writer wrapped onto\n  three lines\ntype: note\n---',
      ),
    ).toBe('A long title that the writer wrapped onto three lines');
    expect(title('---\ntitle:\n  Starts on the next line\ntype: x\n---')).toBe(
      'Starts on the next line',
    );
  });

  it('reads single-quoted scalars', () => {
    expect(title("---\ntitle: 'It''s quoted: yes'\n---")).toBe("It's quoted: yes");
    expect(title("---\ntitle: 'wrapped onto\n  a second line'\nauthor: alex\n---")).toBe(
      'wrapped onto a second line',
    );
    expect(title("---\ntitle: ''\n---")).toBeUndefined();
    expect(title("---\ntitle: 'null'\n---")).toBe('null');
    expect(title("---\ntitle: 'never closed\n---")).toBe('never closed');
  });

  it('reads double-quoted scalars and their escapes', () => {
    expect(title('---\ntitle: "Say \\"hi\\" \\\\ there: now"\n---')).toBe('Say "hi" \\ there: now');
    expect(title('---\ntitle: "wrapped onto\n  a second line"\ntype: t\n---')).toBe(
      'wrapped onto a second line',
    );
    expect(title('---\ntitle: "joined\\\n  up"\n---')).toBe('joinedup');
    expect(title('---\ntitle: "caf\\u00e9 \\x41 \\U0001F600 tab\\there"\n---')).toBe(
      'caf\u00e9 A \u{1F600} tab here',
    );
    expect(title('---\ntitle: "# not a comment"\n---')).toBe('# not a comment');
    expect(title('---\ntitle: "bad \\xZZ escape"\n---')).toBe('bad \\xZZ escape');
  });

  it('reads block scalars, and takes no list or mapping for a title', () => {
    expect(title('---\ntitle: >-\n  folded over\n  two lines\ntype: t\n---')).toBe(
      'folded over two lines',
    );
    expect(
      frontmatterText(
        parseFrontmatter('---\nsummary: |\n  line one\n  line two\ntitle: T\n---'.split('\n')),
        'summary',
      ),
    ).toBe('line one line two');
    expect(title('---\ntitle:\n  - One\n---')).toBeUndefined();
    expect(title('---\ntitle: [a, b]\n---')).toBeUndefined();
    expect(title('---\ntitle:\n  name: x\n---')).toBeUndefined();
    expect(title('---\ntags:\n- a\n- b\ntitle: After the lists\n---')).toBe('After the lists');
  });
});
