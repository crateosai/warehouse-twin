import { chromium } from 'playwright'
import { resolve } from 'node:path'
import assert from 'node:assert/strict'
import { mkdir } from 'node:fs/promises'

const [target, output] = process.argv.slice(2)
const url = new URL(target)
assert.equal(url.hostname, '127.0.0.1')
await mkdir(output, { recursive: true })
const browser = await chromium.launch({ args: ['--use-gl=angle','--use-angle=swiftshader','--enable-unsafe-swiftshader'] })
try {
  const page = await browser.newPage({ viewport: { width: 1440, height: 960 } })
  page.setDefaultTimeout(180_000)
  const errors = []
  page.on('pageerror', e => errors.push(e.message))
  page.on('response', r => { if (r.status() >= 400) errors.push(r.url()) })
  await page.route('**/*', route => new URL(route.request().url()).origin === url.origin ? route.continue() : route.abort())
  await page.goto(new URL('?dataset=shift&renderMetrics=1', url).href)
  const canvas = page.locator('canvas[data-scene-ready="true"]').first()
  await canvas.waitFor()
  const button = name => page.getByRole('button', { name, exact: true })
  const capture = async (name, label) => {
    await button(label).click()
    await page.getByRole('slider', {name: 'Replay position'}).hover()
    assert.equal(await button(label).getAttribute('aria-pressed'), 'true')
    await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))))
    await page.waitForFunction(() => document.querySelector('canvas[data-scene-ready="true"]')?.dataset.frameIdle === 'true')
    assert.ok(Number(await canvas.getAttribute('data-draw-calls')) > 0)
    await page.screenshot({path: resolve(output, name + '.png')})
    return canvas.screenshot()
  }
  const yard = await capture('yard', 'Yard')
  const overview = await capture('overview', 'Overview')
  assert.ok(!yard.equals(overview), 'Yard and overview frames are identical')
  const heat = await capture('density', 'Pick density')
  const traffic = await capture('traffic', 'Traffic')
  assert.ok(!overview.equals(heat) && !traffic.equals(heat) && !traffic.equals(overview))
  assert.deepEqual(errors, [])
} finally {
  await browser.close()
}
