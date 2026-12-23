// Run after npm ci in ui/. Reuse the app's Playwright and Chromium.
import { fileURLToPath } from 'node:url'
import { chromium } from '../../ui/node_modules/@playwright/test/index.mjs'

const browser = await chromium.launch()
try {
  const page = await browser.newPage({ viewport: { width: 1280, height: 640 } })
  await page.goto(new URL('index.html', import.meta.url).href)
  // Start at an integer pixel to avoid an extra row from fractional layout above the card.
  await page.addStyleTag({
    content: 'body { padding: 0 } main { display: flex; flex-direction: column } .social { order: -1 }',
  })
  await page.evaluate(async () => {
    const terrain = new Image()
    terrain.src = 'terrain.svg'
    await terrain.decode()
  })
  for (const mark of ['index', 'orbit']) {
    await page.locator('#' + mark).check()
    await page.locator('.social img').evaluateAll(images => Promise.all(images.map(i => i.decode())))
    await page.locator('.social').screenshot({
      path: fileURLToPath(new URL(`social-${mark}.png`, import.meta.url)),
    })
  }
} finally {
  await browser.close()
}
