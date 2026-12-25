// Lets a part of the page rest under a sheet: nothing in it can be reached. Two sheets can lie
// over one part, and it stays at rest until the last of them is gone.

const sheets = new WeakMap<Element, number>();

/** Makes `element` inert until the returned call. One that is inert already is not ours. */
export function rest(element: Element): () => void {
  const over = sheets.get(element) ?? 0;
  if (over === 0 && element.hasAttribute('inert')) return () => undefined;
  sheets.set(element, over + 1);
  element.setAttribute('inert', '');
  let held = true;
  return () => {
    if (!held) return;
    held = false;
    const left = (sheets.get(element) ?? 1) - 1;
    sheets.set(element, left);
    if (left === 0) element.removeAttribute('inert');
  };
}
