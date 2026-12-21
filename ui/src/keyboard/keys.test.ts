import { describe, expect, it } from 'vitest';

import { isCharacterKey, isPaletteChord, isTyping } from './keys';

function key(init: KeyboardEventInit, target?: HTMLElement): KeyboardEvent {
  const event = new KeyboardEvent('keydown', init);
  if (target) Object.defineProperty(event, 'target', { value: target });
  return event;
}

describe('the keyboard rules', () => {
  it('knows when a key would type into something', () => {
    const text = document.createElement('input');
    const box = document.createElement('input');
    box.type = 'checkbox';
    const editable = document.createElement('div');
    editable.contentEditable = 'true';
    // jsdom does not compute isContentEditable.
    Object.defineProperty(editable, 'isContentEditable', { value: true });
    expect(isTyping(text)).toBe(true);
    expect(isTyping(document.createElement('textarea'))).toBe(true);
    expect(isTyping(document.createElement('select'))).toBe(true);
    expect(isTyping(editable)).toBe(true);
    expect(isTyping(box)).toBe(false);
    expect(isTyping(document.createElement('button'))).toBe(false);
    expect(isTyping(null)).toBe(false);
  });

  it('takes Cmd+K and Ctrl+K, and nothing else, for the palette', () => {
    expect(isPaletteChord(key({ key: 'k', metaKey: true }))).toBe(true);
    expect(isPaletteChord(key({ key: 'K', ctrlKey: true }))).toBe(true);
    expect(isPaletteChord(key({ key: 'k' }))).toBe(false);
    expect(isPaletteChord(key({ key: 'k', ctrlKey: true, altKey: true }))).toBe(false);
    expect(isPaletteChord(key({ key: 'k', ctrlKey: true, shiftKey: true }))).toBe(false);
  });

  it('lets a printable shortcut fire only without Cmd, Ctrl or Alt, outside a field', () => {
    const div = document.createElement('div');
    expect(isCharacterKey(key({ key: 'g' }, div))).toBe(true);
    expect(isCharacterKey(key({ key: '?', shiftKey: true }, div))).toBe(true);
    expect(isCharacterKey(key({ key: 'g', ctrlKey: true }, div))).toBe(false);
    expect(isCharacterKey(key({ key: 'g', altKey: true }, div))).toBe(false);
    expect(isCharacterKey(key({ key: 'g' }, document.createElement('input')))).toBe(false);
  });
});
