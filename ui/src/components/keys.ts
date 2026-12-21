/** ⌘ on Apple systems, Ctrl elsewhere. */
export function modKeyLabel(platform: string = navigator.platform): string {
  return /Mac|iPhone|iPad|iPod/i.test(platform) ? '⌘' : 'Ctrl';
}
