import { chromium } from 'playwright'
import { captureStudyFrame } from './study-capture.mjs'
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
  await page.goto(new URL('?dataset=shift&renderMetrics=1&captureFrames=1&fidelity=simple', url).href)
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
    const data = await canvas.evaluate(element => {
      const sample = document.createElement('canvas')
      sample.width = sample.height = 96
      const ctx = sample.getContext('2d')
      ctx.drawImage(element, 0, 0, 96, 96)
      const pixels = ctx.getImageData(0, 0, 96, 96).data
      if (new Set(new Uint32Array(pixels.buffer)).size < 16) throw new Error('Blank demo frame')
      return element.toDataURL('image/png')
    })
    const png = Buffer.from(data.split(',')[1], 'base64')
    await captureStudyFrame(() => png, output, name + '.png')
    return png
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
