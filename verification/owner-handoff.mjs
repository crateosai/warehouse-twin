import assert from 'node:assert/strict'
import { mkdir, readFile, writeFile } from 'node:fs/promises'
import { resolve } from 'node:path'
import { chromium } from 'playwright'
import { unzipSync } from 'fflate'

const [, , url, directory] = process.argv
if (!url || !directory) throw Error('Supply a preview URL and new evidence directory')
const browser = await chromium.launch({ args: ['--enable-unsafe-swiftshader'] })
try {
  const page = await browser.newPage({ viewport: { width: 1440, height: 960 } })
  page.setDefaultTimeout(90000)
  const errors = []
  page.on('pageerror', (error) => errors.push(error.message))
  page.on('request', (r) => {
    if (/^https?:/.test(r.url()) && (r.method() !== 'GET' || new URL(r.url()).origin !== new URL(url).origin))
      errors.push(r.method() + ' ' + r.url())
  })
  await page.goto(url)
  await page.getByRole('button', {name:'Create warehouse'}).click()
  const form = page.getByRole('dialog', { name: 'Create warehouse' })
  const plan = await form.locator('#warehouse-drop').evaluate((zone) => {
    const canvas = document.createElement('canvas')
    canvas.width = 920
    canvas.height = 620
    const c = canvas.getContext('2d')
    c.fillStyle = '#ffffff'
    c.fillRect(0, 0, 920, 620)
    c.fillStyle = '#16314e'
    c.font = 'bold 22px sans-serif'
    c.fillText('Small picking warehouse     •     Floor plan R3', 60, 40)
    c.lineWidth = 4
    c.strokeStyle = '#16314e'
    c.strokeRect(60, 80, 800, 480)
    c.font = '18px sans-serif'
    c.fillText('40 m', 430, 594)
    c.fillText('24 m', 6, 320)
    c.font = 'bold 18px sans-serif'
    for (const [x, y, id] of [
      [260, 230, 'B-07'],
      [260, 390, 'B-08'],
      [660, 230, 'J-11'],
      [660, 390, 'J-12'],
    ]) {
      c.fillStyle = '#c5ddec'
      c.fillRect(x - 40, y - 50, 80, 100)
      c.strokeRect(x - 40, y - 50, 80, 100)
      c.fillStyle = '#16314e'
      c.fillText(id, x - 21, y + 6)
    }
    c.fillText('Storage', 425, 130)
    c.fillStyle = '#af5520'
    c.fillRect(400, 555, 120, 10)
    c.fillText('Exit D', 430, 540)
    const data = canvas.toDataURL().split(',')[1]
    const transfer = new DataTransfer()
    transfer.items.add(
      new File([Uint8Array.from(atob(data), (ch) => ch.charCodeAt(0))], 'annex.png', { type: 'image/png' }),
    )
    zone.dispatchEvent(new DragEvent('drop', { dataTransfer: transfer, bubbles: true, cancelable: true }))
    return data
  })
  const csv =
    'Transaction,ConfirmedUTC,PickBin,Article,Eaches,OpeningEachesAtBin\nT-4,2026-11-03T13:04:00Z,J-12,RED,3,15\nT-1,2026-11-03T13:01:00Z,B-07,BLUE,2,18\nT-3,2026-11-03T13:03:00Z,J-11,RED,4,17\nT-2,2026-11-03T13:02:00Z,B-08,BLUE,1,16\n'
  await form.getByLabel('Choose warehouse files').setInputFiles([
    { name: 'WMS picks.csv', mimeType: 'text/csv', buffer: Buffer.from(csv) },
    {
      name: 'site.txt',
      mimeType: 'text/plain',
      buffer: Buffer.from(
        'Site OSPREY. Toronto. WMS confirmed unit picks, first shelf level only. No operator tracking. Plan R3 is a top-down drawing to scale. Ceiling 6 m. Rack height 2.1 m.',
      ),
    },
  ])
  const downloading = page.waitForEvent('download')
  await form.getByRole('button', { name: 'Download agent handoff' }).click()
  const zip = await readFile(await (await downloading).path())
  const files = unzipSync(zip)
  const manifest = JSON.parse(Buffer.from(files['manifest.json']).toString())
  assert.equal(manifest.files.length, 3)
  assert.equal(Buffer.from(files[manifest.files[0].path]).toString('base64'), plan)
  assert.equal(Buffer.from(files[manifest.files[1].path]).toString(), csv)
  assert.deepEqual(errors, [])
  await mkdir(directory)
  await writeFile(resolve(directory, 'warehouse-agent-handoff.zip'), zip)
  await writeFile(resolve(directory, 'plan.png'), files[manifest.files[0].path])
  console.log(manifest)
} finally {
  await browser.close()
}
