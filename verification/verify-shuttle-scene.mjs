import assert from 'node:assert/strict'
import { gunzipSync } from 'node:zlib'
import { mkdir, readFile, writeFile } from 'node:fs/promises'
import { basename, dirname, join, resolve } from 'node:path'
import { chromium } from 'playwright'
import { preview } from 'vite'
import { captureStudyFrame } from './study-capture.mjs'

const [dist, output] = process.argv.slice(2)
if (!dist || !output) throw new Error('Usage: node verification/verify-shuttle-scene.mjs <app-dist-directory> <evidence-directory>')

async function readCanvas(page) {
  const url = await page.locator('canvas').evaluate(canvas => {
    const sample = document.createElement('canvas')
    sample.width = sample.height = 64
    const ctx = sample.getContext('2d')
    ctx.drawImage(canvas, 0, 0, 64, 64)
    const pixels = ctx.getImageData(0, 0, 64, 64).data
    if (new Set(new Uint32Array(pixels.buffer)).size < 16) throw new Error('Blank handoff frame')
    return canvas.toDataURL('image/png')
  }, undefined, { timeout: 30_000 })
  return Buffer.from(url.split(',')[1], 'base64')
}

async function capture(page, name, readFrame = () => page.screenshot({ type: 'png', timeout: 30_000 })) {
  const slider = page.getByRole('slider', { name: 'Replay position' })
  await slider.hover()
  await page.waitForFunction(() => document.querySelector('canvas')?.dataset.frameIdle === 'true',
    null, { timeout: 90_000 })
  await captureStudyFrame(readFrame, output, name)
}

const distPath = resolve(dist)
const server = await preview({
  configFile: false,
  root: dirname(distPath),
  build: { outDir: basename(distPath) },
  preview: { host: '127.0.0.1', port: 0 },
})
let browser
let context
try {
  const address = server.httpServer.address()
  assert.ok(address && typeof address === 'object')
  const landing = `http://127.0.0.1:${address.port}/?fidelity=simple`
  browser = await chromium.launch({
    channel: process.env.PLAYWRIGHT_CHANNEL,
    args: ['--use-gl=angle', '--use-angle=swiftshader', '--enable-unsafe-swiftshader'],
  })
  await mkdir(output, { recursive: true })
  context = await browser.newContext({ viewport: { width: 1440, height: 1000 } })
  await context.tracing.start({ snapshots: true })
  const page = await context.newPage()
  page.on('pageerror', error => console.error(error))
  page.setDefaultTimeout(90_000)
  await page.goto(landing, { waitUntil: 'domcontentloaded' })
  const demoUrl = async name => {
    const link = await page.getByRole('link', { name }).getAttribute('href')
    assert.ok(link)
    const url = new URL(link, landing)
    url.searchParams.set('renderMetrics', '1')
    return url.href
  }
  const shuttle = new URL(await demoUrl('Shuttle storage'))
  shuttle.searchParams.set('captureFrames', '1')
  const target = shuttle.href
  const cartUrl = await demoUrl('Cart picking')
  const robotUrl = await demoUrl('Robot-assisted picking')
  await page.goto(target, { waitUntil: 'domcontentloaded' })
  const facilityResponse = await page.request.get(new URL('dataset/shuttle/facility.json', target).href)
  assert.ok(facilityResponse.ok(), 'Shuttle facility is served')
  const facility = await facilityResponse.json()
  const openingTotes = Object.values(facility.master.shuttleStorage).reduce((count, bank) => count + bank.totes.length, 0)
  const slider = page.getByRole('slider', { name: 'Replay position' })
  const snapshot = async () => ({
    time: Number(await slider.getAttribute('aria-valuenow')),
    ...(await page.locator('canvas').evaluate(canvas => ({
      stored: Number(canvas.dataset.storedTotes),
      active: Number(canvas.dataset.activeShuttleMachines),
      drawCalls: Number(canvas.dataset.drawCalls),
    }))),
  })
  await page.waitForFunction(() => Number(document.querySelector('canvas')?.dataset.storedTotes) > 10_000, null, { timeout: 90_000 })
  const bounds = await slider.boundingBox()
  assert.ok(bounds)
  const reset = async () => {
    await slider.dispatchEvent('pointerdown', { clientX: bounds.x, pointerId: 1 })
    await slider.dispatchEvent('pointerup', { pointerId: 1 })
    await page.waitForFunction(({ time, stored }) => {
      const position = document.querySelector('[aria-label="Replay position"]')?.getAttribute('aria-valuenow')
      return Number(position) === time && Number(document.querySelector('canvas')?.dataset.storedTotes) === stored
    }, { time: facility.meta.windowStart, stored: openingTotes })
  }
  await reset()
  const initial = await snapshot()
  await page.mouse.click(bounds.x + bounds.width * 0.5, bounds.y + bounds.height * 0.5)
  await page.waitForFunction(previous => {
    const time = Number(document.querySelector('[aria-label="Replay position"]')?.getAttribute('aria-valuenow'))
    return time > previous && Number(document.querySelector('canvas')?.dataset.activeShuttleMachines) > 0
  }, initial.time)
  const working = await snapshot()
  assert.notEqual(working.stored, initial.stored)
  assert.ok(working.drawCalls > 0)
  await capture(page, 'shuttle-warehouse.png')

  await reset()
  const rewound = await snapshot()
  assert.equal(rewound.stored, initial.stored)
  assert.equal(rewound.active, initial.active)
  const beltView = page.getByRole('button', { name: 'Takeaway belt', exact: true })
  if (!(await beltView.isVisible())) await page.getByRole('button', { name: /^Camera view,/ }).click()
  await beltView.click()
  const tasks = JSON.parse(gunzipSync(await readFile(join(distPath, 'dataset/shuttle/handling.json.gz'))))
  const x = facility.meta.layout.outbound.belt.path[1][0]
  const station = Object.values(facility.master.locations).filter(loc => loc.type === 'GTP_STATION')
    .sort((a, b) => Math.abs(a.pos[0] - x) - Math.abs(b.pos[0] - x))[0]
  const close = tasks.find(t => t.type === 'CARTON_CLOSE' && t.fromLoc === station.id)
  const seek = async time => {
    const { windowStart, windowEnd } = facility.meta
    const clientX = bounds.x + bounds.width * (time - windowStart) / (windowEnd - windowStart)
    await slider.dispatchEvent('pointerdown', { clientX, pointerId: 1 })
    await slider.dispatchEvent('pointerup', { clientX, pointerId: 1 })
    await page.waitForFunction(t => Math.abs(Number(document.querySelector('[aria-label="Replay position"]').getAttribute('aria-valuenow')) - t) < 2, time)
  }
  const transferAt = async fraction => {
    const time = close.endTs - Math.min(6000, close.endTs - close.startTs) * (1 - fraction)
    await seek(time)
    const handle = await page.waitForFunction(({id, time}) =>
      JSON.parse(document.querySelector('canvas')?.dataset.transfers ?? '[]').find(t => t.carton === id && Math.abs(t.at - time) < 2),
      { id: close.lpn, time })
    return handle.jsonValue()
  }
  const shot = name => capture(page, name + '.png', () => readCanvas(page))
  const placed = await transferAt(0.9)
  assert.equal(placed.box[0], station.pos[0])
  await shot('takeaway')
  await page.mouse.move(720, 500)
  await page.mouse.wheel(0, -2700)
  const carried = await transferAt(0.5)
  assert.equal(carried.operator, close.operatorId)
  assert.ok(carried.box[1] > placed.box[1])
  assert.ok(Math.abs(Math.hypot(carried.worker[0] - carried.box[0], carried.worker[2] - carried.box[2]) - 0.54) < 0.01)
  await shot('carry')
  await transferAt(0.77)
  await shot('lower')
  await seek(close.endTs + 450)
  await shot('released')
  await page.close()

  const cartPage = await context.newPage()
  await cartPage.goto(cartUrl, { waitUntil: 'domcontentloaded' })
  const cartSlider = cartPage.getByRole('slider', { name: 'Replay position' })
  await cartSlider.waitFor({ timeout: 90_000 })
  const aisles = cartPage.getByRole('button', { name: 'Pick aisles' })
  if (!(await aisles.isVisible())) await cartPage.getByRole('button', { name: /^Camera view,/ }).click()
  await aisles.waitFor()
  assert.equal(await cartPage.getByLabel('Visible robots').count(), 0)
  const cartBounds = await cartSlider.boundingBox()
  assert.ok(cartBounds)
  await cartPage.mouse.click(cartBounds.x + cartBounds.width * 0.3, cartBounds.y + cartBounds.height * 0.5)
  await cartPage.waitForFunction(() => {
    const stats = document.querySelector('canvas')?.dataset
    return Number(stats?.visiblePickCarts) > 0 && Number(stats?.visibleTruckRigs) > 0
  }, null, { timeout: 90_000 })
  const cart = await cartPage.locator('canvas').evaluate(canvas => ({
    visiblePickCarts: Number(canvas.dataset.visiblePickCarts), visibleTruckRigs: Number(canvas.dataset.visibleTruckRigs),
    drawCalls: Number(canvas.dataset.drawCalls),
  }))
  await capture(cartPage, 'cart-warehouse.png')
  await cartPage.close()

  const robotPage = await context.newPage()
  await robotPage.goto(robotUrl, { waitUntil: 'domcontentloaded' })
  const robotSlider = robotPage.getByRole('slider', { name: 'Replay position' })
  await robotSlider.waitFor({ timeout: 90_000 })
  const zone = robotPage.getByRole('button', { name: 'Robot zone' })
  if (!(await zone.isVisible())) await robotPage.getByRole('button', { name: /^Camera view,/ }).click()
  await zone.waitFor()
  const robotBounds = await robotSlider.boundingBox()
  assert.ok(robotBounds)
  await robotPage.mouse.click(robotBounds.x + robotBounds.width * 0.3, robotBounds.y + robotBounds.height * 0.5)
  await robotPage.waitForFunction(() => Number(document.querySelector('canvas')?.dataset.visibleTruckRigs) > 0, null, { timeout: 90_000 })
  const robots = {
    visibleRobots: Number((await robotPage.getByLabel('Visible robots').innerText()).replace(/\D/g, '')),
    ...(await robotPage.locator('canvas').evaluate(canvas => ({
      visiblePickCarts: Number(canvas.dataset.visiblePickCarts), visibleTruckRigs: Number(canvas.dataset.visibleTruckRigs),
      drawCalls: Number(canvas.dataset.drawCalls),
    }))),
  }
  assert.ok(robots.visibleRobots > 0)
  assert.equal(robots.visiblePickCarts, 0)
  await capture(robotPage, 'robot-warehouse.png')
  const evidence = JSON.stringify({ initial, working, rewound, carried, placed, cart, robots }, null, 2)
  await writeFile(join(output, 'shuttle-scene.json'), `${evidence}\n`)
  console.log(evidence)
} finally {
  try {
    await context?.tracing.stop({ path: join(output, 'study-trace.zip') })
  } finally {
    try { await browser?.close() } finally { await server.close() }
  }
}
