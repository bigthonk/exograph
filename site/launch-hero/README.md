# Atlas homepage

The [homepage](../index.html) uses `.launch-hero` in [style.css](../style.css).
Its `[data-poster]` slot holds a small [SVG](atlas.svg) of the fictional
Kestrel correction. Keep dimensions and alt text on the image. Any future
video needs approval and an explicit play action before loading.

Follow the [local checks](../README.md#check-the-launch-locally) or run
`node --test site/launch-hero/hero.test.mjs` after installing the UI browser
dependencies and committing. The tests serve the Pages export of `HEAD`
locally. They check cold loads at 390, 768 and 1280 px, keyboard navigation,
large labels, both themes, reduced motion and the routes without scripts.
