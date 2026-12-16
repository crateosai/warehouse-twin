import { strictEqual } from 'node:assert/strict'
import { execFile } from 'node:child_process'
import { mkdir, stat, writeFile } from 'node:fs/promises'
import { arch, cpus, platform } from 'node:os'
import { dirname, join, resolve } from 'node:path'
import { setTimeout as sleep } from 'node:timers/promises'
import { parseArgs, promisify } from 'node:util'
import { fixturePickFaces, loadLiveFixtureFacility, syntheticPick } from './live-fixture.mjs'
import { gatewayJson, liveUrl, sendPicks } from './live-http.mjs'
import { connectOperator, launchOperatorBrowser, operatorViewport, waitForSequence } from './live-operator.mjs'

const { positionals, values } = parseArgs({
  allowPositionals: true,
  options: {
    'steady-seconds': { type: 'string', default: '3600' },
    'burst-seconds': { type: 'string', default: '60' },
  },
})
const [target, facilityPath, output] = positionals
if (positionals.length !== 3) {
  console.error('Usage: npm --prefix verification run profile:live -- <local-gateway-url> <facility.json> <new-evidence-directory> [--steady-seconds 3600] [--burst-seconds 60]')
  process.exit(2)
}
const reader = process.env.TWIN_LIVE_READER_TOKEN
const producer = process.env.TWIN_LIVE_PRODUCER_TOKEN
if (!reader || !producer) throw new Error('Set separate gateway producer and reader tokens in your environment')
const steadySeconds = Number(values['steady-seconds'])
const burstSeconds = Number(values['burst-seconds'])
if (!Number.isSafeInteger(steadySeconds) || steadySeconds < 20 || !Number.isSafeInteger(burstSeconds) || burstSeconds < 1) {
  throw new Error('Use at least 20 steady-state seconds and one burst second')
}
const facility = await loadLiveFixtureFacility(facilityPath)
const { address, endpoint } = liveUrl(target, facility.site)
if (!['127.0.0.1', 'localhost', '[::1]'].includes(address.hostname)) {
  throw new Error('Run Chromium and the gateway on the same machine for a shared measurement clock')
}
const opening = await gatewayJson(endpoint, 'snapshot', reader)
strictEqual(opening.cursor.sequence, 0, 'Use a fresh synthetic gateway database for each profile')
const evidence = resolve(output)
await mkdir(dirname(evidence), { recursive: true })
await mkdir(evidence)

function p95(values) {
  const sorted = [...values].sort((left, right) => left - right)
  return sorted.length ? sorted[Math.ceil(sorted.length * 0.95) - 1] : null
}

function padProfileRecord(observation) {
  const details = observation['twin:record']
  details.verificationEvidence = ''
  const paddingBytes = 4 * 1024 - Buffer.byteLength(JSON.stringify(observation))
  details.verificationEvidence = 'x'.repeat(paddingBytes)
}

function watchVisibleEvidence() {
  const seen = new Set()
  window.twinVisibleSamples = []
  const output = () => document.querySelector('output[aria-label="Last confirmed pick"]')
  let scheduled = false
  const observer = new MutationObserver(() => {
    const eventId = output()?.dataset.eventId
    if (!eventId || scheduled || seen.has(eventId)) return
    scheduled = true
    requestAnimationFrame(() => requestAnimationFrame(() => {
      scheduled = false
      const element = output()
      const id = element?.dataset.eventId
      const clock = element?.dataset.receivedAt
      if (!id || !clock || seen.has(id) || !element.textContent.trim() || !element.getClientRects().length) return
      seen.add(id)
      window.twinVisibleSamples.push({ eventId: id, receivedAt: Number(clock), displayedAt: Date.now() })
    }))
  })
  observer.observe(document, { subtree: true, attributes: true, childList: true, attributeFilter: ['data-event-id'] })
}

async function waitForPaintedScene(page, location) {
  const canvas = page.locator('canvas[data-warehouse-scene="3d"]')
  await page.waitForFunction(expected => {
    const element = document.querySelector('canvas[data-warehouse-scene="3d"]')
    return element?.dataset.settledPickFace === expected
  }, location, { timeout: 45_000 })
  await page.waitForFunction(async () => {
    const element = document.querySelector('canvas[data-warehouse-scene="3d"]')
    const gl = element?.getContext('webgl2')
    const fence = gl?.fenceSync(gl.SYNC_GPU_COMMANDS_COMPLETE, 0)
    if (!gl || !fence) throw new Error('Cannot verify the WebGL render queue')
    gl.flush()
    try {
      while (true) {
        await new Promise(resolve => requestAnimationFrame(resolve))
        const status = gl.clientWaitSync(fence, 0, 0)
        if (status === gl.WAIT_FAILED) throw new Error('The WebGL renderer lost its command queue')
        if (status === gl.ALREADY_SIGNALED || status === gl.CONDITION_SATISFIED) return true
      }
    } finally {
      gl.deleteSync(fence)
    }
  }, undefined, { timeout: 45_000 })
  await canvas.screenshot({ timeout: 45_000 })
}

async function resources(clients) {
  const gateway = await gatewayJson(endpoint, 'metrics', reader)
  const gatewayPid = Number(process.env.TWIN_LIVE_GATEWAY_PID)
  let gatewayRssBytes = null
  if (gatewayPid > 0 && Number.isSafeInteger(gatewayPid)) {
    const { stdout } = await promisify(execFile)('ps', ['-o', 'rss=', '-p', String(gatewayPid)])
    gatewayRssBytes = Number(stdout.trim()) * 1024
    if (!gatewayRssBytes) throw new Error('Failed to read gateway RSS')
  }
  const state = process.env.TWIN_LIVE_STATE
  const sqliteBytes = state ? await Promise.all(['', '-wal', '-shm'].map(async (suffix) => {
    try {
      return (await stat(`${state}${suffix}`)).size
    } catch (error) {
      if (suffix && error.code === 'ENOENT') return 0
      throw error
    }
  })) : null
  const browserHeap = await Promise.all(clients.map(({ cdp }) => cdp.send('Runtime.getHeapUsage')))
  return { at: Date.now(), gateway, gatewayRssBytes, sqliteBytes, browserHeap, harnessRssBytes: process.memoryUsage().rss }
}

const faces = fixturePickFaces(facility, 100)
const monitoredFaces = faces.filter((_, index) => index % 20 === 0)
const observedFaces = new Set(monitoredFaces.map(({ location }) => location))
const firstHalf = Math.floor(steadySeconds / 2)
const phases = [
  { name: 'steady-before', seconds: firstHalf, rate: 10 },
  { name: 'burst', seconds: burstSeconds, rate: 50 },
  { name: 'steady-after', seconds: steadySeconds - firstHalf, rate: 10 },
]
const fullRun = steadySeconds === 3_600 && burstSeconds === 60
const browsers = []
try {
  const clients = []
  for (const face of monitoredFaces) {
    const browser = await launchOperatorBrowser()
    browsers.push(browser)
    const page = await browser.newPage({ locale: 'en-US', viewport: operatorViewport })
    await page.addInitScript(watchVisibleEvidence)
    const replies = []
    page.on('response', (response) => {
      const pathname = new URL(response.url()).pathname
      if (pathname.startsWith('/live/v1/')) replies.push(`${pathname}=${response.status()}`)
    })
    try {
      await connectOperator(page, address, facility.site, reader)
    } catch (error) {
      throw new Error(`Could not open profile reader ${clients.length + 1} (${replies.join(', ') || 'no gateway replies'})`, { cause: error })
    }
    await page.getByRole('combobox', { name: 'Pick face' }).selectOption(face.location)
    await waitForPaintedScene(page, face.location)
    await page.getByRole('status', { name: 'Feed status' }).filter({ hasText: 'Freshness unknown' }).waitFor()
    clients.push({ face, page, cdp: await page.context().newCDPSession(page) })
  }
  const samples = new Map()
  const resourceSamples = [await resources(clients)]
  strictEqual(resourceSamples[0].gateway.activeClients, clients.length, 'All five live streams are connected before the workload starts')
  const phaseResults = []
  const runId = 'profile-v1'
  let index = 0
  let largestEventBytes = 0
  let paddedEvents = 0
  let { progressToken: previousToken } = await gatewayJson(endpoint, 'progress', producer)
  let nextResources = Date.now() + 60_000

  for (const { name, seconds, rate } of phases) {
    const start = Date.now()
    const launchDelays = []
    for (let number = 0; number < seconds * rate; number++) {
      const eventTime = start + Math.floor(number * 1_000 / rate)
      const remaining = eventTime - Date.now()
      if (remaining > 0) await sleep(remaining)
      const face = faces[index % faces.length]
      const event = syntheticPick(facility, face, { runId, index: ++index, eventTime })
      if (index % 7 === 0) {
        padProfileRecord(event)
        paddedEvents++
      }
      const bytes = Buffer.byteLength(JSON.stringify(event))
      largestEventBytes = Math.max(largestEventBytes, bytes)
      const sentAt = Date.now()
      launchDelays.push(sentAt - eventTime)
      const progressToken = `profile-v1:${index}`
      const accepted = await sendPicks(endpoint, producer, [event], { token: progressToken, previousToken })
      strictEqual(accepted.results[0].status, 'accepted', `Accept profile observation ${index}`)
      strictEqual(accepted.cursor.sequence, index, 'Every event receives one contiguous cursor')
      strictEqual(accepted.progressToken, progressToken, 'Source and journal progress commit together')
      previousToken = progressToken
      if (observedFaces.has(face.location)) samples.set(event.eventID, { name, face: face.location, eventTime, sentAt, sequence: index })
      if (Date.now() >= nextResources) {
        resourceSamples.push(await resources(clients))
        nextResources = Date.now() + 60_000
      }
    }
    phaseResults.push({ name, seconds, targetEventsPerSecond: rate, count: rate * seconds,
      elapsedMs: Date.now() - start, launchDelayP95Ms: p95(launchDelays), largestLaunchDelayMs: Math.max(...launchDelays) })
    resourceSamples.push({ phaseEnd: name, ...await resources(clients) })
    console.log(JSON.stringify(phaseResults.at(-1)))
  }

  await Promise.all(clients.map(({ page }) => waitForSequence(page, index, 20_000)))
  await sleep(250)
  const final = await resources(clients)
  resourceSamples.push(final)
  const browserReports = await Promise.all(clients.map(async ({ page, face }) => {
    const measures = await page.evaluate(() => {
      const { liveAppliedCount, liveCoalescedCount, liveSequence } = document.querySelector('[data-live-monitor]').dataset
      return { applied: Number(liveAppliedCount), coalesced: Number(liveCoalescedCount), sequence: Number(liveSequence), samples: window.twinVisibleSamples }
    })
    const comparable = measures.samples.map((sample) => {
      const expected = samples.get(sample.eventId)
      if (!expected || expected.face !== face.location || !Number.isSafeInteger(sample.receivedAt) || sample.displayedAt < sample.receivedAt) {
        throw new Error('Browser displayed an observation with invalid timing evidence')
      }
      return { ...expected, ...sample, visibleMs: sample.displayedAt - sample.receivedAt, sourceToGatewayMs: sample.receivedAt - expected.eventTime }
    })
    const expected = [...samples.values()].filter((sample) => sample.face === face.location)
    const steady = comparable.filter(({ name }) => name !== 'burst')
    const burst = comparable.filter(({ name }) => name === 'burst')
    return { face: face.location, applied: measures.applied, coalesced: measures.coalesced, sequence: measures.sequence,
      expectedVisible: expected.length, expectedSteady: expected.filter(({ name }) => name !== 'burst').length,
      visibleSamples: comparable.length, steadySamples: steady.length, burstSamples: burst.length,
      steadyP95Ms: p95(steady.map(({ visibleMs }) => visibleMs)), burstP95Ms: p95(burst.map(({ visibleMs }) => visibleMs)), samples: comparable }
  }))
  const allSamples = browserReports.flatMap((view) => view.samples)
  const steady = allSamples.filter(({ name }) => name !== 'burst')
  const report = {
    methodology: 'Same-host epoch clock. A sample is a visible pick-inspector update after two animation frames. Five independent Chromium processes each observe one fixed face. Before ingestion, each viewport renders its selected 3D scene through WebGL and Chromium composition. The applied journal cursor and count are measured separately from displayed samples.',
    profile: fullRun ? 'reference' : 'abbreviated', startedAt: resourceSamples[0].at, completedAt: final.at,
    environment: { node: process.version, chromium: browsers[0].version(), renderer: 'WebGL 2 with SwiftShader (simple fidelity)', viewport: operatorViewport,
      platform: platform(), arch: arch(), cpu: cpus()[0]?.model, logicalCpus: cpus().length },
    workload: { site: facility.site, events: index, pickFaces: faces.length, browserCount: clients.length, largestEventBytes, paddedEvents, phases: phaseResults },
    result: { steadyP95Ms: p95(steady.map(({ visibleMs }) => visibleMs)),
      syntheticSourceToGatewayP95Ms: p95(steady.map(({ sourceToGatewayMs }) => sourceToGatewayMs)),
      burstP95Ms: p95(allSamples.filter(({ name }) => name === 'burst').map(({ visibleMs }) => visibleMs)) },
    resources: resourceSamples, browserReports,
  }
  await writeFile(join(evidence, 'live-profile.json'), `${JSON.stringify(report, null, 2)}\n`)
  console.log(JSON.stringify({ profile: report.profile, workload: report.workload, result: report.result }))
  for (const view of browserReports) {
    strictEqual(view.sequence, index, `${view.face} reached the final journal cursor`)
    strictEqual(view.applied, index, `${view.face} applied all accepted events`)
    if (view.steadySamples < Math.ceil(view.expectedSteady * 0.9) || view.steadyP95Ms === null) {
      throw new Error(`${view.face} has insufficient displayed samples to measure p95`)
    }
    if (view.steadyP95Ms >= 2_000) throw new Error(`${view.face} steady-state p95 is ${view.steadyP95Ms} ms`)
  }
  strictEqual(largestEventBytes, 4 * 1024, 'Profile covers 4 KiB records at the event size ceiling')
  strictEqual(final.gateway.activeClients, clients.length, 'All five live streams remain connected')
  strictEqual(final.gateway.head, index, 'Gateway journal head includes every acknowledged record')
  strictEqual(final.gateway.currentQueueBytes, 0, 'Gateway drained the client queues')
  strictEqual(final.gateway.overflowDisconnects, 0, 'Normal reference workload fits the client queues')
  if (final.gateway.maxObservedQueueBytes > final.gateway.maxQueueBytes) throw new Error('Client queue exceeded the configured byte limit')
  if (final.gateway.retainedEvents > final.gateway.maxJournalEntries) throw new Error('Journal exceeded the configured event limit')
  if (fullRun) {
    strictEqual(final.gateway.retentionMs, 30 * 60_000, 'Reference profile uses the 30-minute retention window')
    if (final.gateway.floor < 1) throw new Error('Reference profile did not exercise expiry of retained history')
  }
  if (fullRun && phaseResults.some(({ elapsedMs, seconds }) => elapsedMs > seconds * 1_050)) {
    throw new Error('Producer missed the reference profile throughput')
  }
  await clients[0].page.screenshot({ path: join(evidence, 'live-profile.png'), timeout: 5_000 }).catch((error) => {
    console.warn(`Could not capture optional profile screenshot: ${error.message}`)
  })
} finally {
  await Promise.all(browsers.map((browser) => browser.close()))
}
