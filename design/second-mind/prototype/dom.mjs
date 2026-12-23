// @ts-check
// Building and updating elements. Text goes in as text, never as markup.

/**
 * @typedef {string | Node | null | undefined | false} Child
 * @typedef {Record<string, string | boolean | null | undefined | ((event: any) => void)>} Props
 */

/**
 * @template {keyof HTMLElementTagNameMap} T
 * @param {T} tag
 * @param {Props} [props] `onclick` and the like add listeners; true sets an empty attribute.
 * @param {...Child} children
 * @returns {HTMLElementTagNameMap[T]}
 */
export function h(tag, props = {}, ...children) {
  const el = document.createElement(tag);
  for (const [name, value] of Object.entries(props)) {
    if (typeof value === 'function') el.addEventListener(name.replace(/^on/, ''), value);
    else if (value === true) el.setAttribute(name, '');
    else if (typeof value === 'string') el.setAttribute(name, value);
  }
  el.append(...children.filter((c) => c !== null && c !== undefined && c !== false));
  return el;
}

/** The element that stands for something selectable. @param {string} item @param {ParentNode} root */
export function itemIn(item, root) {
  return /** @type {HTMLElement | null} */ (
    root.querySelector(`[data-item="${CSS.escape(item)}"]:not([hidden])`)
  );
}

/**
 * Shows `items` in `list`, keeping the element of an item that stays, so focus and place
 * stay with it.
 *
 * @template T
 * @param {HTMLElement} list
 * @param {readonly T[]} items
 * @param {(item: T) => string} keyOf
 * @param {(item: T) => HTMLElement} make
 * @param {(el: HTMLElement, item: T) => void} fill
 */
export function keyed(list, items, keyOf, make, fill) {
  /** @type {Map<string, HTMLElement>} */
  const old = new Map();
  for (const el of list.children) {
    if (el instanceof HTMLElement && el.dataset['key']) old.set(el.dataset['key'], el);
  }
  items.forEach((item, i) => {
    const key = keyOf(item);
    let el = old.get(key);
    if (!el) {
      el = make(item);
      el.dataset['key'] = key;
    }
    old.delete(key);
    fill(el, item);
    // Moving an element drops its focus, so move only what is out of place.
    if (list.children[i] !== el) list.insertBefore(el, list.children[i] ?? null);
  });
  for (const el of old.values()) el.remove();
}
