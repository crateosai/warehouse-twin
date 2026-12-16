import { execFileSync } from 'node:child_process'
import assert from 'node:assert/strict'
import { chromium } from 'playwright'
import { zipSync } from 'fflate'
import { mkdir, readFile } from 'node:fs/promises'
import { resolve } from 'node:path'
const base = process.argv[2] ?? 'http://127.0.0.1:8848/'
const root = process.argv[3]
if (root) await mkdir(root, { recursive: true })
const browser = await chromium.launch({ args: ['--enable-unsafe-swiftshader'] })
const page = await browser.newPage({ viewport: { width: 1440, height: 940 } })
page.setDefaultTimeout(45000)
const errors = []
page.on('pageerror', (e) => {
  console.log(e)
  errors.push(e.message)
})
page.on('request', (req) => {
  if (/^https?:/.test(req.url()) && (new URL(req.url()).origin !== new URL(base).origin || req.method() !== 'GET'))
    errors.push(req.url())
})
const button = (name) => page.getByRole('button', { name, exact: true })
const link = (name) => page.getByRole('link', { name, exact: true })
const canvas = page.locator('canvas[data-scene-ready="true"]')
const library = page.getByRole('region', { name: 'My warehouses' })
const shot = async (name) => {
  if (root) await page.screenshot({ path: resolve(root, name + '.png') })
}
const home = async () => {
  await link('Main menu').click()
  await button('Create warehouse').waitFor()
}
async function checkHelp(targets) {
  const dialog = page.getByRole('dialog', { name: /help/i })
  const search = dialog.getByRole('searchbox')
  await button('Help').click()
  await search.fill('unknown topic')
  await dialog.getByText(/No matching guides/).waitFor()
  await search.fill('  ')
  assert.equal(await dialog.locator('details[name=help-topic] > summary').count(), targets.length)
  await page.keyboard.press('Escape')
  await dialog.waitFor({ state: 'hidden' })
  for (const [index, target] of targets.entries()) {
    await page.keyboard.press('?')
    await dialog.locator('details[name=help-topic] > summary').nth(index).click()
    if (index === 0) {
      await page.context().grantPermissions(['clipboard-read', 'clipboard-write'])
      await button('Copy for my agent').click()
      const brief = await page.evaluate(() => navigator.clipboard.readText())
      assert.ok(brief.includes('Twin guide v1 • ' + target))
      assert.ok(!brief.includes(page.url()))
      if (target === 'playback') assert.ok(brief.includes('viewer • Synthetic data · Event replay'))
    }
    await dialog.getByRole('button', { name: /Show me/ }).click()
    await dialog.waitFor({ state: 'hidden' })
    assert.equal(await page.locator(':focus').getAttribute('data-guide'), target)
  }
}
try {
  for (const [mode, workers, robots] of [
    ['recorded', 0, 0],
    ['reconstructed', 1, 0],
    ['synthetic', 1, 1],
  ]) {
    await page.goto(base + '?dataset=osprey&mode=' + mode + '&renderMetrics=1&fidelity=simple')
    await canvas.waitFor({ timeout: 90_000 })
    await page.waitForFunction(() => document.querySelector('canvas[data-fleet]'))
    const fleet = async () => JSON.parse(await canvas.getAttribute('data-fleet'))
    const before = await fleet()
    assert.equal(before.worker.length, workers)
    assert.equal(before.amrChassis.length, robots)
    if (workers) {
      await button('Play').click()
      await page.waitForFunction((old) => {
        const current = JSON.parse(document.querySelector('canvas[data-fleet]').dataset.fleet)
        return Object.keys(old).every(
          (k) => !old[k].length || JSON.stringify(current[k]) !== JSON.stringify(old[k]),
        )
      }, before)
      await button('Pause').click()
    }
    const label = {
      recorded: 'Synthetic data · Event replay',
      reconstructed: 'Synthetic data · Estimated routes',
      synthetic: 'Generated picks · Simulation',
    }
    await page.getByText(label[mode], { exact: true }).waitFor()
    if (mode === 'recorded') {
      const text = await page.locator('body').innerText()
      assert.doesNotMatch(text, /UPH|Productivity|No findings|costs [0-9]/i)
      assert.match(text, /Units handled/i)
      assert.match(text, /Elapsed/i)
      await page.getByText(/checks available|No alerts from the checks run/).click()
      await page.getByText('Pick queues need queue times at pick locations.').waitFor()
      await button('Check dimensions').click()
      const review = page.getByRole('dialog', { name: 'Check dimensions' })
      await review.getByText(/B-07.*8 inferred sections/).waitFor()
      await review.getByRole('button', { name: 'Close' }).click()
      const href = await page.locator('link[rel="help"]').getAttribute('href')
      const response = await page.request.get(new URL(href, page.url()).href)
      const cli = resolve(import.meta.dirname, '../scripts/guide.mjs')
      assert.deepEqual(
        await response.json(),
        JSON.parse(execFileSync(process.execPath, [cli, 'list', '--json'], { encoding: 'utf8' })),
      )
      await button('Play').click()
      await button('Pause').waitFor()
      await checkHelp(['playback', 'camera', 'overlay-help', 'compose', 'compare', 'main-menu'])
      await button('Play').waitFor()
      await page.setViewportSize({ width: 800, height: 800 })
      await button('Help').focus()
      await page.keyboard.press('Space')
      await page.getByRole('searchbox').fill('camera')
      await page.getByText('Move around the 3D warehouse').click()
      await button('Show me · camera controls').click()
      assert.equal(await page.locator(':focus').getAttribute('data-guide'), 'camera')
      await page.setViewportSize({ width: 1440, height: 940 })
    }
    await shot(mode)
    console.log(mode, before, await fleet())
  }
  await home()
  assert.equal(await library.count(), 0)
  assert.equal(await page.getByLabel('Choose warehouse files').count(), 0)
  assert.equal(await page.getByText(/Synthetic data · Event replay/).count(), 0)
  await page.setViewportSize({ width: 390, height: 844 })
  await button('Create warehouse').click()
  await page.getByLabel('Files to upload').waitFor()
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
  await button('Close').click()
  await page.setViewportSize({ width: 1440, height: 940 })
  assert.equal(await button('Small picking warehouse').count(), 0)
  await shot('gallery')
  await button('Import replay').click()
  await page.locator('img').evaluateAll((images) => Promise.all(images.map((image) => image.decode())))
  await shot('import')
  await button('Try sample files').click()
  const selected = page.getByLabel('Selected files')
  await selected.waitFor()
  for (const name of ['facility.json', 'events.epcis.json', 'handling.json'])
    await selected.getByText(name, { exact: true }).waitFor()
  assert.equal(await page.getByRole('checkbox', { name: /Save in My warehouses/ }).isChecked(), false)
  await shot('sample-files')
  await button('Use my files').click()
  assert.equal(await selected.count(), 0)
  await button('Try sample files').click()
  await button('Open replay').click()
  await canvas.waitFor({ timeout: 90_000 })
  const timeline = page.getByRole('slider', { name: 'Replay position' })
  const track = await timeline.boundingBox()
  await timeline.click({ position: { x: track.width * 0.1, y: 8 } })
  await page.getByLabel('Last pick location').filter({ hasText: 'B-07 · BLUE · 16 in replay' }).waitFor()
  await shot('sample-result')
  await home()
  assert.equal(await library.count(), 0)
  await button('Import replay').click()
  await button('Try sample files').click()
  await page.getByText('Compare with modeled movement', { exact: true }).click()
  await button('Configure a run').click()
  await page.getByLabel('Creation mode').waitFor()
  await page.keyboard.press('Escape')
  await checkHelp(['robot-demo', 'warehouses', 'warehouse-drop', 'warehouses'])
  const theme = button('Toggle theme')
  const checkTheme = async (dark) => {
    await theme.waitFor()
    assert.equal(await theme.getAttribute('aria-pressed'), String(dark))
    assert.equal(await page.locator('html').evaluate((el) => el.classList.contains('dark')), dark)
  }
  const checkExamples = async (mode) => {
    const sources = await page.locator('main a img').evaluateAll(async images => {
      await Promise.all(images.map(image => image.decode()))
      return images.map(image => image.currentSrc)
    })
    assert.ok(sources.length >= 2)
    for (const src of sources) assert.ok(src.includes('-' + mode + '-'), src)
    if (root) await page.screenshot({ path: resolve(root, 'examples-' + mode + '.png'), fullPage: true })
  }
  await checkTheme(true)
  await checkExamples('dark')
  await theme.click()
  await checkTheme(false)
  await checkExamples('light')
  await page.reload()
  await checkTheme(false)
  await checkExamples('light')
  await button('Import replay').click()
  const input = page.getByLabel('Choose warehouse files')
  const files = ['facility.json', 'events.epcis.json', 'handling.json'].map((f) =>
    resolve(import.meta.dirname, '../app/src/examples/osprey', f),
  )
  const entries = await Promise.all(
    files.map(async (path) => ({
      name: path.split('/').pop(),
      mimeType: 'application/json',
      buffer: await readFile(path),
    })),
  )
  const events = JSON.parse(entries[1].buffer)
  events.epcisBody.eventList[0].quantityList[0].quantity = 1000
  entries[1].buffer = Buffer.from(JSON.stringify(events))
  const badZip = Buffer.from(zipSync(Object.fromEntries(entries.map((file) => [file.name, file.buffer]))))
  const csv =
    'event_id,event_time,event_type,system,from_location,sku,quantity\nT-1,2026-11-03T13:01:00Z,PICK_CONFIRM,WMS,B-07,BLUE,1000'
  for (const bad of [
    entries,
    [{ name: 'trial.zip', mimeType: 'application/zip', buffer: badZip }],
    [entries[0], { name: 'picks.csv', mimeType: 'text/csv', buffer: Buffer.from(csv) }],
  ]) {
    await input.setInputFiles(bad)
    await button('Open replay').click()
    const message = page.getByRole('alert')
    await message.filter({ hasText: 'Stock unconfirmed' }).waitFor()
    assert.match(await message.innerText(), /982 units.*B-07.*BLUE.*18.*1000.*OSPREY.*T-1.*13:01:00/)
    assert.equal(await canvas.count(), 0)
    assert.equal(new URL(page.url()).searchParams.has('replay'), false)
    await button('Close').click()
    await button('Import replay').click()
  }
  await input.setInputFiles(files)
  await page.getByLabel('Replay name', { exact: true }).fill('Morning picks')
  await button('Open replay').click()
  await canvas.waitFor({ timeout: 90_000 })
  assert.match(page.url(), /replay=[0-9a-f]{64}/)
  await page.reload()
  await canvas.waitFor({ timeout: 90_000 })
  await checkTheme(false)
  await theme.click()
  await checkTheme(true)
  await home()
  await checkTheme(true)
  const openProject = () => library.getByRole('button', { name: /Small picking warehouse/ }).click()
  await openProject()
  await page.getByText('Morning picks', { exact: true }).waitFor()
  await button('Rename').click()
  await page.getByLabel('New replay name').fill('Renamed run')
  await button('Save name').click()
  await page.getByText('Renamed run', { exact: true }).waitFor()
  await button('New scenario').click()
  await page.getByLabel('Creation mode').selectOption('synthetic')
  await page.getByLabel('Workers', { exact: true }).fill('2')
  await page.getByLabel('Replay name', { exact: true }).fill('Team trial')
  await button('Save and open').click()
  await canvas.waitFor({ timeout: 90_000 })
  await home()
  await library.getByRole('img', { name: /3D preview/ }).waitFor()
  const savedImage = library.getByRole('img', { name: /3D preview/ }).first()
  const preview = () => savedImage.evaluate(async img => {
    await img.decode()
    return img.currentSrc
  })
  const darkPreview = await preview()
  await shot('library')
  await theme.click()
  await checkTheme(false)
  assert.ok((await preview()) !== darkPreview, 'Saved warehouse should have a light preview')
  await shot('library-light')
  await theme.click()
  assert.ok((await preview()) === darkPreview, 'Switching back should restore the dark preview')
  await openProject()
  await page.getByText('Team trial', { exact: true }).waitFor()
  assert.equal(await library.getByRole('link', { name: 'Open', exact: true }).count(), 2)
  const download = page.waitForEvent('download')
  await button('Export ZIP').first().click()
  const archive = await download
  assert.equal(archive.suggestedFilename(), 'warehouse-replay.zip')
  page.once('dialog', (d) => d.accept())
  await button('Delete').first().click()
  await page.getByText('Team trial', { exact: true }).waitFor({ state: 'hidden' })
  await button('Close').click()
  await button('Import replay').click()
  await input.setInputFiles({
    name: 'roundtrip.zip',
    mimeType: 'application/zip',
    buffer: await (await import('node:fs/promises')).readFile(await archive.path()),
  })
  await page.getByRole('checkbox', { name: /Save in My warehouses/ }).uncheck()
  await button('Open replay').click()
  await canvas.waitFor({ timeout: 90_000 })
  await page.getByText('Generated picks · Simulation', { exact: true }).waitFor()
  await home()
  await openProject()
  await page.getByText('Renamed run', { exact: true }).waitFor()
  assert.equal(await library.getByRole('link', { name: 'Open', exact: true }).count(), 1)
  assert.deepEqual(errors, [])
  console.log('PASS: persistent reload, rename, generation, grouping, export, deletion, private reopen')
} catch (e) {
  console.error((await page.locator('body').innerText()).slice(0, 1500))
  throw e
} finally {
  await browser.close()
}
