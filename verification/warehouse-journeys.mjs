import { match, strictEqual } from 'node:assert'
import { readFile } from 'node:fs/promises'
import { join } from 'node:path'
import { unzipSync } from 'fflate'

export async function verifyWarehouseInputs(page, { url, evidenceDirectory }) {
  const datasetUrl = (dataset) => {
    const target = new URL(url)
    target.searchParams.set('dataset', dataset)
    return target.href
  }
  const replay = page.getByRole('slider', { name: 'Replay position' })

  await page.goto(datasetUrl('shift'))
  await replay.waitFor()
  await replay.press('ArrowRight')
  await page.getByText('Last pick: A11E01-L0', { exact: true }).waitFor()

  await page.goto(datasetUrl('moved-pick'))
  await replay.waitFor()
  await replay.press('ArrowRight')
  await page.getByText('Last pick: A11E01-L1', { exact: true }).waitFor()
  await page.screenshot({ path: join(evidenceDirectory, 'moved-pick.png') })

  const rejections = {}
  for (const [dataset, expected] of [
    ['invalid-bin', /E0007886: unknown location UNKNOWN-BIN/],
    ['unknown-sku', /E0007886: unknown sku "UNKNOWN-SKU"/],
    ['missing-timestamp', /E0007886: invalid event time, time zone offset, or site/],
    ['unsupported-profile', /Expected an EPCIS 2\.0 document using the Warehouse Twin 1\.0\.0 profile/],
  ]) {
    await page.goto(datasetUrl(dataset))
    const error = page.getByRole('alert')
    await error.waitFor()
    rejections[dataset] = await error.innerText()
    match(rejections[dataset], expected)
    await page.screenshot({ path: join(evidenceDirectory, `${dataset}.png`) })
  }

  await page.goto(datasetUrl('csv-pick'))
  await replay.waitFor()
  await replay.press('ArrowRight')
  await page.getByText('Last pick: A11E01-L0', { exact: true }).waitFor()
  await page.getByRole('button', { name: 'Why this view?' }).click()
  const grounding = page.locator('#overlay-evidence').getByText(/motion modeled/)
  await grounding.waitFor()
  match(await grounding.innerText(), /layout synthetic.*motion modeled/)
  await page.screenshot({ path: join(evidenceDirectory, 'csv-pick.png') })
  return { originalBin: 'A11E01-L0', movedBin: 'A11E01-L1', csvBin: 'A11E01-L0', rejections, csvGrounding: await grounding.innerText() }
}

export async function verifyRobots(page, { url, evidenceDirectory }) {
  const demo = new URL(url)
  demo.searchParams.delete('dataset')
  demo.searchParams.delete('live')
  await page.goto(demo.href)
  strictEqual(await page.title(), 'Warehouse Twin · Warehouse replay and simulation')
  await page.getByText('Warehouse Twin', { exact: true }).waitFor()
  await page.getByRole('heading', { name: 'Warehouse replay and simulation' }).waitFor()
  strictEqual(await page.locator('canvas').count(), 0, 'Landing page does not open WebGL')
  strictEqual(await page.getByRole('link', { name: 'Live picks' }).count(), 0)
  const modelFiles = new Set()
  page.on('response', response => {
    const path = new URL(response.url()).pathname
    if (response.ok() && path.endsWith('.glb')) modelFiles.add(path.split('/').pop())
  })
  await page.getByRole('link', { name: 'Robot picking' }).click()
  await page.getByRole('slider', { name: 'Replay position' }).waitFor()
  const camera = page.getByRole('button', { name: 'Robot zone', exact: true })
  strictEqual(await camera.getAttribute('aria-pressed'), 'true', 'Robot camera selected')
  await page.locator('canvas').first().waitFor({ state: 'visible' })
  const fleetLabel = page.getByText(/^Robots: [1-9]\d*$/)
  await fleetLabel.waitFor()
  await page.getByText('Synthetic data · Simulation', { exact: true }).waitFor()
  const fleet = await fleetLabel.innerText()
  strictEqual(fleet, 'Robots: 27')
  for (const id of ['worker', 'order-picker', 'pallet', 'semi-truck', 'amr']) {
    strictEqual(modelFiles.has(id + '.glb'), true, 'Robot picking loads ' + id)
  }
  strictEqual(await page.getByRole('link', { name: 'Live picks' }).count(), 0)
  strictEqual(await page.getByRole('heading', { name: 'Warehouse replay and simulation' }).count(), 0)
  await page.screenshot({ path: join(evidenceDirectory, 'robot-zone.png') })
  await page.getByRole('link', { name: 'Main menu', exact: true }).click()
  await page.getByRole('link', { name: 'Warehouse shift' }).click()
  await page.getByRole('button', { name: 'Yard', exact: true }).waitFor()
  return { fleet, camera: 'Robot zone', liveHidden: true, shiftSelectable: true }
}

export async function verifyDisabledLiveRoute(page, { url }) {
  const demo = new URL(url)
  demo.searchParams.delete('dataset')
  demo.searchParams.set('live', 'DC-01')
  await page.goto(demo.href, { waitUntil: 'domcontentloaded' })
  await page.getByRole('heading', { name: 'Warehouse replay and simulation' }).waitFor()
  strictEqual(await page.locator('canvas').count(), 0, 'Disabled live route opens the landing page')
  return true
}

export async function verifyDemoCreation(page, { url }) {
  const layout = await page.request.get(new URL('dataset/facility.json', url).href)
  strictEqual(layout.ok(), true, 'Synthetic facility is available')
  const requests = []
  const logRequest = request => requests.push(request.method())
  page.on('request', logRequest)
  try {
    const landing = new URL(url)
    landing.searchParams.delete('dataset')
    landing.searchParams.delete('live')
    await page.goto(landing.href)
    await page.getByRole('button', {name:'Create warehouse'}).click()
    const library = page.getByRole('dialog', { name: 'Create warehouse' })
    const plan = await library.locator('#warehouse-drop').evaluate(zone => {
      const canvas = document.createElement('canvas')
      canvas.width = 480
      canvas.height = 280
      const context = canvas.getContext('2d')
      context.fillStyle = '#f8fafc'
      context.fillRect(0, 0, 480, 280)
      context.strokeStyle = '#334155'
      context.lineWidth = 3
      context.strokeRect(40, 35, 400, 200)
      context.fillStyle = '#0284c7'
      context.fillRect(150, 80, 35, 105)
      context.fillRect(250, 80, 35, 105)
      context.fillStyle = '#0f172a'
      context.font = '16px sans-serif'
      context.fillText('40 m', 220, 260)
      const data = canvas.toDataURL('image/png').split(',')[1]
      const files = new DataTransfer()
      files.items.add(new File([Uint8Array.from(atob(data), char => char.charCodeAt(0))], 'floor-plan.png', { type: 'image/png' }))
      zone.dispatchEvent(new DragEvent('drop', { dataTransfer: files, bubbles: true, cancelable: true }))
      return data
    })
    const preview = library.getByRole('img', { name: 'Preview of floor-plan.png' })
    await preview.waitFor()
    strictEqual(await preview.evaluate(img => img.decode().then(() => img.naturalWidth)), 480)
    const downloading = page.waitForEvent('download')
    await library.getByRole('button', { name: 'Download agent handoff' }).click()
    const download = await downloading
    strictEqual(download.suggestedFilename(), 'warehouse-agent-handoff.zip')
    const archive = unzipSync(await readFile(await download.path()))
    const manifest = JSON.parse(Buffer.from(archive['manifest.json']).toString())
    strictEqual(manifest.files.length, 1)
    strictEqual(manifest.files[0].name, 'floor-plan.png')
    strictEqual(Buffer.from(archive[manifest.files[0].path]).toString('base64'), plan)
    match(Buffer.from(archive['AGENT-HANDOFF.md']).toString(), /\.agents\/skills\/build-warehouse-twin\/SKILL\.md/)
    await library.getByRole('button', { name: 'Remove floor-plan.png' }).click()

    const csv = { name: 'pick.csv', mimeType: 'text/csv', buffer: await readFile(new URL('./fixtures/pick.csv', import.meta.url)) }
    const fileInput = library.getByLabel('Choose warehouse files')
    await fileInput.setInputFiles([csv, { name: 'invalid.json', mimeType: 'application/json', buffer: Buffer.from('{}') }])
    const create = library.getByRole('button', { name: 'Open replay' })
    await create.click()
    await library.getByRole('alert').waitFor()
    await library.getByRole('button', { name: 'Remove invalid.json' }).click()
    await fileInput.setInputFiles({ name: 'facility.json', mimeType: 'application/json', buffer: await layout.body() })
    await create.click()
    await library.waitFor({ state: 'hidden' })
    await page.locator('canvas[data-warehouse-scene="3d"][data-scene-ready="true"]').waitFor()
    await page.getByRole('slider', { name: 'Replay position' }).press('ArrowRight')
    await page.getByText('Last pick: A11E01-L0', { exact: true }).waitFor()

    await page.goto(landing.href)
    await page.getByRole('button', {name:'Create warehouse'}).click()
    const bundleFiles = await Promise.all(['facility.json', 'events.epcis.json.gz', 'handling.json.gz'].map(async name => {
      const response = await page.request.get(new URL(`dataset/${name}`, url).href)
      strictEqual(response.ok(), true, name)
      return { name, mimeType: 'application/octet-stream', buffer: await response.body() }
    }))
    await fileInput.setInputFiles(bundleFiles)
    await create.click()
    await page.locator('canvas[data-warehouse-scene="3d"][data-scene-ready="true"]').waitFor()
    await page.getByRole('slider', { name: 'Replay position' }).press('ArrowRight')
    await page.getByText('Last pick: A11E01-L0', { exact: true }).waitFor()
    strictEqual(requests.every(method => method === 'GET'), true, 'Files are processed without an upload')
    return { floorPlanPreviewed: true, handoffPreservedImage: true, invalidLayoutRejected: true, bundleReopened: true, pick: 'A11E01-L0', uploaded: false }
  } finally {
    page.off('request', logRequest)
  }
}

export async function verifyEquipmentComponents(page, { url, evidenceDirectory }) {
  const results = {}
  for (const [dataset, usesRobot] of [['conveyor-only', false], ['conveyor-mixed', true]]) {
    const target = new URL(url)
    target.searchParams.set('dataset', dataset)
    const models = new Set()
    const trackModel = request => {
      const path = new URL(request.url()).pathname
      if (path.endsWith('.glb')) models.add(path.split('/').at(-1))
    }
    page.on('request', trackModel)
    try {
      const scanStand = page.waitForResponse(response => new URL(response.url()).pathname.endsWith('/models/scan-stand.glb'))
      await page.goto(target.href)
      strictEqual((await scanStand).ok(), true, 'Registered Blender model loaded')
      await page.locator('canvas').first().waitFor({ state: 'visible' })
      strictEqual(models.has('amr.glb'), usesRobot, 'Load only the models used by that layout')

      const replay = page.getByRole('slider', { name: 'Replay position' })
      const equipment = page.getByRole('region', { name: 'Equipment status' })
      await replay.press('ArrowRight')
      await equipment.getByText(/outbound-belt.*faulted.*Blocked photo eye/).waitFor()
      await page.screenshot({ path: join(evidenceDirectory, `${dataset}-fault.png`) })
      await replay.press('ArrowRight')
      await equipment.getByText(/outbound-belt.*running/).waitFor()
      await replay.press('ArrowLeft')
      await equipment.getByText(/outbound-belt.*faulted/).waitFor()
      results[dataset] = { models: [...models].sort(), replayedFaultAndRecovery: true }
    } finally {
      page.off('request', trackModel)
    }
  }
  return results
}

export async function verifySorters(page, { url, evidenceDirectory }) {
  const layouts = {}
  for (const upstream of ['pack', 'conveyor']) {
    const target = new URL(url)
    target.searchParams.set('dataset', `sorter-${upstream}`)
    target.searchParams.set('renderMetrics', '1')
    await page.goto(target.href)
    const canvas = page.locator('canvas[data-draw-calls]').first()
    await canvas.waitFor({ state: 'visible' })
    const equipmentBatches = Number(await canvas.getAttribute('data-equipment-batches'))
    const drawCalls = Number(await canvas.getAttribute('data-draw-calls'))
    if (equipmentBatches <= 0 || drawCalls <= 0) throw new Error(`Missing renderer metrics for the ${upstream} sorter`)
    await page.getByRole('slider', { name: 'Replay position' }).press('ArrowRight')
    await page.getByRole('region', { name: 'Equipment status' }).getByText(/outbound-sorter.*running/).waitFor()
    await page.screenshot({ path: join(evidenceDirectory, `sorter-${upstream}.png`) })
    layouts[upstream] = { equipmentBatches, drawCalls }
  }
  return layouts
}
