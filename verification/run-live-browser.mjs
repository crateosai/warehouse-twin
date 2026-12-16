import { deepStrictEqual, strictEqual } from 'node:assert/strict'
import { mkdir, readFile, writeFile } from 'node:fs/promises'
import { dirname, join, resolve } from 'node:path'
import { fixturePickFaces, loadLiveFixtureFacility, mapWarehouseLedgerPick, syntheticPick } from './live-fixture.mjs'
import { gatewayJson, liveUrl, sendPicks } from './live-http.mjs'
import { connectOperator, launchOperatorBrowser, operatorViewport, waitForPick, waitForSequence, waitForViewSequence } from './live-operator.mjs'

const [, , target, facilityPath, output] = process.argv
if (!target || !facilityPath || !output || process.argv.length !== 5) {
  console.error('Usage: npm --prefix verification run live:browser -- <gateway-url> <facility.json> <new-evidence-directory>')
  process.exit(2)
}
const producer = process.env.TWIN_LIVE_PRODUCER_TOKEN
const reader = process.env.TWIN_LIVE_READER_TOKEN
if (!producer || !reader) throw new Error('Set separate gateway producer and reader tokens in your environment')
const facility = await loadLiveFixtureFacility(facilityPath)
const [face] = fixturePickFaces(facility, 1)
const { address, endpoint } = liveUrl(target, facility.site)
const opening = await gatewayJson(endpoint, 'snapshot', reader)
strictEqual(opening.cursor.sequence, 0, 'Use a fresh synthetic gateway database for this journey')

const evidence = resolve(output)
await mkdir(dirname(evidence), { recursive: true })
await mkdir(evidence)

const browser = await launchOperatorBrowser()
try {
  const normal = await browser.newPage({ locale: 'en-US', viewport: operatorViewport })
  await connectOperator(normal, address, facility.site, reader)
  await waitForSequence(normal, opening.cursor.sequence)
  await normal.close()

  const page = await browser.newPage({ locale: 'en-US', viewport: operatorViewport })
  await page.addInitScript(() => {
    const fetchNetwork = window.fetch.bind(window)
    let stream
    let offline = false
    window.fetch = (input, init) => {
      const { pathname } = new URL(input instanceof Request ? input.url : input, location.href)
      if (!pathname.startsWith('/live/v1/') || !pathname.endsWith('/events')) return fetchNetwork(input, init)
      if (offline) return Promise.reject(new TypeError('Simulated loss of the live stream'))
      stream = new AbortController()
      const original = init?.signal ?? (input instanceof Request ? input.signal : undefined)
      const signal = original ? AbortSignal.any([stream.signal, original]) : stream.signal
      return fetchNetwork(input, { ...init, signal })
    }
    window.twinTransportFault = {
      disconnect() { offline = true; stream?.abort() },
      reconnect() { offline = false },
    }
  })
  const streamCursors = []
  page.on('request', (request) => {
    const url = new URL(request.url())
    if (url.pathname.endsWith('/events')) streamCursors.push(Number(url.searchParams.get('after')))
  })

  const report = { site: facility.site, face: face.location, checks: { nativeBrowserConnect: true, warehouseScene3d: true } }
  const status = page.getByRole('status', { name: 'Feed status' })
  const expectMarkers = (count) => page.locator(`canvas[data-warehouse-scene="3d"][data-confirmed-picks="${count}"]`).waitFor()
  const expectStatus = (text, timeout = 15_000) => status.filter({ hasText: new RegExp(`\\b${text}\\b`) }).waitFor({ timeout })
  const expectPick = (record) => waitForPick(page, record?.eventID ?? null)
  const submit = (record, progress = {}) => sendPicks(endpoint, producer, [record], progress)
  const accept = async (record) => {
    const result = await submit(record)
    strictEqual(result.results[0].status, 'accepted', `Accept ${record.eventID}`)
    return result.cursor.sequence
  }

  await connectOperator(page, address, facility.site, reader)
  const chooseFace = (location) => page.getByRole('combobox', { name: 'Pick face' }).selectOption(location)
  await chooseFace(face.location)
  await expectPick(null)
  await expectStatus('Freshness unknown')
  report.checks.empty = true

  const start = Date.now()
  const pick = (index, age) => syntheticPick(facility, face, { runId: 'browser-witness', index, eventTime: start - age })
  const first = pick(1, 3_000)
  const [firstCursor] = await Promise.all([accept(first), expectStatus('Live')])
  await waitForSequence(page, firstCursor)
  await expectPick(first)
  await expectMarkers(1)
  const duplicate = await submit(first)
  strictEqual(duplicate.results[0].status, 'duplicate')
  strictEqual(duplicate.cursor.sequence, firstCursor, 'Retry leaves the journal cursor unchanged')
  report.checks.duplicate = duplicate.results[0].eventId

  const delayed = pick(2, 4_000)
  const delayedCursor = await accept(delayed)
  await waitForSequence(page, delayedCursor)
  await expectPick(first)
  report.checks.delayed = { accepted: delayed.eventID, shown: first.eventID }

  await page.getByRole('button', { name: 'Pause live view' }).click()
  const newer = pick(3, 2_000)
  const newerCursor = await accept(newer)
  await waitForSequence(page, newerCursor)
  await expectPick(first)
  const rewind = page.getByRole('button', { name: 'Rewind one receipt' })
  await rewind.click()
  await waitForViewSequence(page, firstCursor)
  await expectPick(first)
  await rewind.click()
  await waitForViewSequence(page, opening.cursor.sequence)
  await expectPick(null)
  await expectMarkers(0)
  report.checks.rewindBeforeFirst = true
  await page.getByRole('button', { name: 'Return to live' }).click()
  await expectPick(newer)
  await expectMarkers(1)

  await page.evaluate(() => window.twinTransportFault.disconnect())
  await expectStatus('Disconnected')
  const hidden = pick(4, 1_000)
  const hiddenCursor = await accept(hidden)
  await expectPick(newer)
  const resumeAt = Date.now()
  await page.evaluate(() => window.twinTransportFault.reconnect())
  await waitForSequence(page, hiddenCursor)
  await expectPick(hidden)
  strictEqual(streamCursors.at(-1), newerCursor, 'Resumed stream starts after the last applied cursor')
  report.checks.reconnect = { after: streamCursors.at(-1), shown: hidden.eventID, resumeMs: Date.now() - resumeAt }

  await expectStatus('Stale', 35_000)
  const checkIn = await sendPicks(endpoint, producer, [], {})
  deepStrictEqual(checkIn.results, [])
  strictEqual(checkIn.cursor.sequence, hiddenCursor, 'Source liveness does not change the event cursor')
  await expectStatus('Live')
  report.checks.silentThenEmptyPoll = true

  const ledgerRow = JSON.parse(await readFile(new URL('./fixtures/live-warehouse-ledger.json', import.meta.url), 'utf8'))
  const ledger = mapWarehouseLedgerPick(facility, { ...ledgerRow, confirmed_at: new Date().toISOString() })
  const ledgerCursor = await accept(ledger)
  await waitForSequence(page, ledgerCursor)
  await chooseFace(ledgerRow.bin_code)
  await expectPick(ledger)
  const visibleLedgerPick = await page.getByLabel('Last confirmed pick').textContent()
  strictEqual(visibleLedgerPick, `${ledgerRow.item_code} · ${ledgerRow.picked.count} ${ledgerRow.picked.unit.toLowerCase()}`)
  await page.getByRole('region', { name: 'Pick evidence' }).locator(`time[datetime="${ledger.eventTime}"]`).first().waitFor()
  report.checks.independentSourceShape = { eventId: ledger.eventID, displayed: visibleLedgerPick, eventTime: ledger.eventTime }
  await page.screenshot({ path: join(evidence, 'live-operator.png') })

  const declaration = { ...ledger, errorDeclaration: { declarationTime: new Date().toISOString() } }
  const invalid = await submit(declaration)
  strictEqual(invalid.results[0].status, 'quarantined', 'Shared ID does not hide the declaration')
  strictEqual(invalid.cursor.sequence, ledgerCursor)
  await expectStatus('Stale')
  await expectPick(ledger)
  report.checks.quarantinedDeclaration = true
  await page.screenshot({ path: join(evidence, 'stale-operator.png') })
  await writeFile(join(evidence, 'live-browser.json'), `${JSON.stringify(report, null, 2)}\n`)
  console.log(JSON.stringify(report))
} finally {
  await browser.close()
}
