# Homepage

The homepage animates the same public history as Atlas. The silent film loads on request.

Follow the [local checks](../README.md#check-the-launch-locally) or run
`node --test site/launch-hero/hero.test.mjs` after installing the UI browser
dependencies and committing. The tests serve the Pages export of `HEAD`
locally. They check cold loads at 390, 768 and 1280 px, keyboard navigation,
large labels, both themes, reduced motion and the routes without scripts.
