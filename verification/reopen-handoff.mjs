import assert from 'node:assert/strict'
import { resolve } from 'node:path'
import { chromium } from 'playwright'

const [, , url, directory] = process.argv
const browser = await chromium.launch({ args: ['--enable-unsafe-swiftshader'] })
try {
  const page = await browser.newPage({ viewport: { width: 1440, height: 960 } })
  // Software WebGL can take longer than 30 s to draw the first frame of an imported replay.
  page.setDefaultTimeout(90000)
  const errors = []
  page.on('pageerror', (error) => {
    console.error(error)
    errors.push(error.message)
  })
  page.on('request', (r) => {
    if (/^https?:/.test(r.url()) && (r.method() !== 'GET' || new URL(r.url()).origin !== new URL(url).origin))
      errors.push(r.method() + ' ' + r.url())
  })
  await page.goto(url)
  await page.getByRole('button', {name:'Import replay'}).click()
  await page
    .getByLabel('Choose warehouse files')
    .setInputFiles(
      ['facility.json', 'events.epcis.json', 'handling.json'].map((name) => resolve(directory, 'bundle', name)),
    )
  await page.getByRole('button', { name: 'Open replay' }).click()
  const opened = Date.now()
  try {
    await page.locator('canvas[data-warehouse-scene="3d"][data-scene-ready="true"]').waitFor()
    console.log('3D scene ready after ' + ((Date.now() - opened) / 1000).toFixed(1) + ' s')
    const slider = page.getByRole('slider', { name: 'Replay position' })
    await page.getByText('Plan drawing', { exact: true }).waitFor()
    for (const name of ['Traffic', 'Congestion'])
      assert.equal(await page.getByRole('button', { name, exact: true }).isDisabled(), true)
    const { width } = await slider.boundingBox()
    const output = page.getByLabel('Last pick location')
    const positions = {}
    async function landmark(bin) {
      const label = page.getByText(bin, { exact: true })
      await label.waitFor()
      const rect = await label.boundingBox()
      positions[bin] = [rect.x + rect.width / 2, rect.y + rect.height / 2]
    }
    for (const [fraction, bin, stock] of [
      [0.1, 'B-07', 'BLUE · 16'],
      [0.4, 'B-08', 'BLUE · 15'],
      [0.8, 'J-11', 'RED · 13'],
      [0.1, 'B-07', 'BLUE · 16'],
    ]) {
      await slider.click({ position: { x: width * fraction, y: 10 } })
      await output.filter({ hasText: bin + ' · ' + stock + ' in replay' }).waitFor()
      await landmark(bin)
    }
    await slider.press('ArrowRight')
    await output.filter({ hasText: 'J-12 · RED · 12 in replay' }).waitFor()
    assert.doesNotMatch(await page.locator('body').innerText(), /handle 100%/)
    await landmark('J-12')
    console.log(positions)
    for (const [left, right] of [
      ['B-07', 'J-11'],
      ['B-08', 'J-12'],
    ])
      assert(positions[left][0] < positions[right][0])
    for (const [top, bottom] of [
      ['B-07', 'B-08'],
      ['J-11', 'J-12'],
    ])
      assert(positions[top][1] < positions[bottom][1])
    await page.getByText('Last pick: J-12', { exact: true }).waitFor()
    await page.getByRole('button', { name: 'Pick density', exact: true }).click()
    await page.getByRole('button', { name: 'None', exact: true }).click()
    await page.screenshot({ path: resolve(directory, 'replay.png') })
    console.log('PASS: 3D scene, four pick balances, reverse seek, overlay availability and local-only requests')
    assert.deepEqual(errors, [])
  } catch (error) {
    console.error('Replay state', await page.evaluate(() => ({
      elapsedMs: Math.round(performance.now()),
      visibility: document.visibilityState,
      canvases: Array.from(document.querySelectorAll('canvas'), canvas => ({
        scene: canvas.dataset.warehouseScene, ready: canvas.dataset.sceneReady,
        width: canvas.width, height: canvas.height, visible: !!canvas.getClientRects().length,
      })),
      errors: Array.from(document.querySelectorAll('[role=alert]'), el => el.textContent),
    })))
    console.error(await page.locator('body').innerText())
    throw error
  }
} finally {
  await browser.close()
}
