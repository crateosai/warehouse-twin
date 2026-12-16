import { strictEqual } from 'node:assert/strict'
import { mkdir, writeFile } from 'node:fs/promises'
import { join } from 'node:path'
import { chromium } from 'playwright'

const [, , target, output] = process.argv
if (!target || !output || process.argv.length !== 4) {
  console.error('Usage: npm run profile:scale -- <app-url> <new-evidence-directory>')
  process.exit(2)
}
const url = new URL(target)
url.searchParams.set('dataset', 'scale')
url.searchParams.set('renderMetrics', '1')
if (!url.searchParams.has('fidelity')) url.searchParams.set('fidelity', 'simple')

const viewport = { width: 1440, height: 1000 }
const browser = await chromium.launch({ args: ['--use-gl=angle', '--use-angle=swiftshader', '--enable-unsafe-swiftshader'] })
try {
  const page = await browser.newPage({ viewport })
  const start = performance.now()
  await page.goto(url.href)
  const canvas = page.locator('canvas[data-draw-calls]').first()
  await canvas.waitFor({ state: 'visible', timeout: 60_000 })
  const loadMs = Math.round(performance.now() - start)
  const equipmentBatches = Number(await canvas.getAttribute('data-equipment-batches'))
  if (equipmentBatches < 1 || equipmentBatches > 64) throw new Error(`Expected between 1 and 64 equipment batches, got ${equipmentBatches}`)

  const replay = page.getByRole('slider', { name: 'Replay position' })
  const seeksMs = []
  for (let i = 0; i < 6; i++) {
    const before = Number(await replay.getAttribute('aria-valuenow'))
    const startSeek = performance.now()
    await replay.press('Shift+ArrowRight')
    strictEqual(Number(await replay.getAttribute('aria-valuenow')), before + 30 * 60_000)
    await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))))
    seeksMs.push(Math.round(performance.now() - startSeek))
  }
  const drawCalls = Number(await canvas.getAttribute('data-draw-calls'))
  if (drawCalls <= 0) throw new Error('The rendered frame has no draw calls')
  const report = { viewport, fidelity: url.searchParams.get('fidelity'), renderer: 'Chromium with SwiftShader',
    equipmentBatches, drawCalls, loadMs, seeksMs }
  await mkdir(output)
  await writeFile(join(output, 'scale-browser.json'), `${JSON.stringify(report, null, 2)}\n`)
  await page.screenshot({ path: join(output, 'scale-browser.png') })
  console.log(JSON.stringify(report))
} finally {
  await browser.close()
}
