import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { createHash, randomBytes } from 'node:crypto'
import { mkdir, mkdtemp, readFile, rm, writeFile } from 'node:fs/promises'
import { connect } from 'node:net'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'

const [entryArgument, facilityArgument, reportArgument, verifySlowReader, ...extra] = process.argv.slice(2)
if (!entryArgument || !facilityArgument || !reportArgument || extra.length ||
    (verifySlowReader !== undefined && verifySlowReader !== '--slow-reader')) {
  throw new Error('Usage: node verification/live-crash.mjs <built gateway entry> <synthetic facility.json> <new report dir> [--slow-reader]')
}

const entry = resolve(entryArgument)
const facilityPath = resolve(facilityArgument)
const reportDirectory = resolve(reportArgument)
const preload = new URL('./live-crash-hook.mjs', import.meta.url).href
const facility = JSON.parse(await readFile(facilityPath, 'utf8'))
const location = Object.values(facility.master.locations).find(({ type }) => ['EACH_PICK', 'CASE_PICK', 'AMR_PICK_STAND'].includes(type))
const sku = Object.keys(facility.master.skus)[0]
assert(location && sku, 'Use a synthetic facility with a pick face and at least one item')
const buildDigest = async () => createHash('sha256').update(await readFile(entry)).digest('hex')
const buildSha256 = await buildDigest()
await mkdir(reportDirectory)
const scratch = await mkdtemp(join(tmpdir(), 'twin-live-crash-'))
const cleanEnvironment = Object.fromEntries(Object.entries(process.env).filter(([key]) =>
  !key.startsWith('TWIN_LIVE_') && !key.startsWith('TWIN_TEST_')))
const sourceId = facility.eventSource ?? 'https://example.invalid/twin/live-crash'
const sourceDigest = createHash('sha256').update(sourceId).digest('hex')
const producerToken = randomBytes(24).toString('base64url')
const readerToken = randomBytes(24).toString('base64url')
const children = new Set()

const environment = {
  ...cleanEnvironment,
  TWIN_LIVE_PORT: '0',
  TWIN_LIVE_FACILITY: facilityPath,
  TWIN_LIVE_STATE: join(scratch, 'gateway.sqlite'),
  TWIN_LIVE_SOURCE_ID: sourceId,
  TWIN_LIVE_READER_TOKEN: readerToken,
  TWIN_LIVE_PRODUCER_TOKEN: producerToken,
}

function syntheticPick(id, eventTime) {
  return {
    type: 'ObjectEvent',
    action: 'OBSERVE',
    bizStep: 'https://ref.gs1.org/cbv/BizStep-picking',
    eventID: `urn:crateos:twin:event:${sourceDigest}:WMS:${eventTime}:${encodeURIComponent(id)}`,
    eventTime: new Date(eventTime).toISOString(),
    eventTimeZoneOffset: '+00:00',
    'twin:site': facility.site,
    readPoint: { id: facility.epcisIdentifiers?.readPoints?.[location.id] ?? `urn:crateos:twin:location:${encodeURIComponent(location.id)}` },
    quantityList: [{ epcClass: facility.epcisIdentifiers?.epcClasses?.[sku] ?? `urn:crateos:twin:item:${encodeURIComponent(sku)}`, quantity: 1 }],
    'twin:record': { system: 'WMS', refs: {} },
  }
}

function deadline(promise, message, ms = 8000) {
  let timer
  const limit = new Promise((_, reject) => {
    timer = setTimeout(() => reject(new Error(message)), ms)
  })
  return Promise.race([promise, limit]).finally(() => clearTimeout(timer))
}

async function launch(stage, statePath = environment.TWIN_LIVE_STATE) {
  const args = stage ? ['--import', preload, entry] : [entry]
  const child = spawn(process.execPath, args, {
    env: { ...environment, TWIN_LIVE_STATE: statePath, TWIN_TEST_CRASH_STAGE: stage },
    stdio: ['ignore', 'pipe', 'pipe'],
  })
  let stdout = ''
  let stderr = ''
  let resolveAddress
  const ready = new Promise(resolvePromise => { resolveAddress = resolvePromise })
  child.stdout.on('data', data => {
    stdout = (stdout + data.toString()).slice(-8192)
    const address = /Twin live gateway (http:\/\/127\.0\.0\.1:\d+)\n/.exec(stdout)?.[1]
    if (address) resolveAddress(address)
  })
  child.stderr.on('data', data => { stderr = (stderr + data.toString()).slice(-8192) })
  const closed = new Promise(resolvePromise => {
    child.once('close', (code, signal) => resolvePromise({ code, signal, stdout, stderr }))
    child.once('error', error => resolvePromise({ code: 1, signal: null, stdout, stderr: error.message }))
  })
  children.add({ child, closed })
  const address = await deadline(Promise.race([ready, closed.then(result => {
    throw new Error(`Gateway exited before its listener started (code ${result.code}, signal ${result.signal}): ${result.stderr.trim()}`)
  })]), 'Gateway did not start on loopback')
  return { address, child, closed }
}

function call(process, path, options = {}) {
  const { producer = false, body } = options
  return fetch(`${process.address}/live/v1/sites/${encodeURIComponent(facility.site)}/${path}`, {
    method: body ? 'POST' : 'GET',
    headers: {
      Authorization: `Bearer ${producer ? producerToken : readerToken}`,
      ...(body && { 'Content-Type': 'application/json' }),
    },
    body: body ? JSON.stringify(body) : undefined,
    signal: AbortSignal.timeout(6500),
  })
}

async function read(process, path, options) {
  const response = await call(process, path, options)
  const value = await response.json()
  assert.equal(response.status, 200, `${path} returned ${response.status} (${value.reason ?? 'unknown reason'})`)
  return value
}

function ingest(process, events, progress) {
  return read(process, 'ingest', { producer: true, body: { events, progress } })
}

async function terminate(process, signal) {
  assert(process.child.kill(signal), `Could not send ${signal} to test gateway`)
  const result = await deadline(process.closed, `Test gateway did not stop after ${signal}`)
  if (signal === 'SIGKILL') assert.equal(result.signal, signal)
  else assert.equal(result.code, 0)
  return result
}

async function verifyCut(process, epoch, sequence, progressToken, lastPickId) {
  const [snapshot, producerPosition] = await Promise.all([read(process, 'snapshot'), read(process, 'progress', { producer: true })])
  assert.equal(snapshot.cursor.epoch, epoch)
  assert.equal(snapshot.cursor.sequence, sequence)
  assert.deepEqual(producerPosition.cursor, snapshot.cursor)
  assert.equal(producerPosition.progressToken, progressToken)
  assert.deepEqual(snapshot.picks.map(pick => pick.id), [lastPickId])
}

async function inject(process, stage, event, progress) {
  await assert.rejects(call(process, 'ingest', { producer: true, body: { events: [event], progress } }),
    { name: 'TypeError' }, 'The killed request must close before an HTTP response is acknowledged')
  const result = await deadline(process.closed, `Test gateway did not stop at ${stage}`)
  assert.equal(result.signal, 'SIGKILL')
  assert(result.stdout.split('\n').includes(`Twin crash injection reached ${stage}`))
}

function after(cursor) {
  return new URLSearchParams({
    after: String(cursor.sequence), epoch: cursor.epoch, revision: cursor.revision,
  }).toString()
}

async function pauseSocket(process, cursor) {
  const origin = new URL(process.address)
  const socket = connect({ host: origin.hostname, port: Number(origin.port) })
  let received = ''
  const response = new Promise((resolvePromise, reject) => {
    socket.once('error', reject)
    socket.once('close', () => reject(new Error('Slow-reader socket closed before SSE headers')))
    socket.on('data', function headers(data) {
      received += data.toString('utf8')
      if (received.includes('\r\n\r\n')) {
        socket.pause()
        socket.off('data', headers)
        resolvePromise(received)
      }
    })
    socket.write(`GET /live/v1/sites/${encodeURIComponent(facility.site)}/events?${after(cursor)} HTTP/1.1\r\n` +
      `Host: ${origin.host}\r\nAuthorization: Bearer ${readerToken}\r\n\r\n`)
  })
  try {
    const headers = await deadline(response, 'Slow reader did not receive its SSE headers')
    assert.match(headers, /^HTTP\/1\.1 200 /)
    assert.match(headers, /\r\ncontent-type: text\/event-stream/i)
    return socket
  } catch (error) {
    socket.destroy()
    throw error
  }
}

async function firstResumedPick(process, cursor) {
  const response = await call(process, `events?${after(cursor)}`)
  assert.equal(response.status, 200)
  const stream = response.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  try {
    while (!buffer.includes('\n\n')) {
      const chunk = await stream.read()
      assert(!chunk.done, 'Resumed stream closed before returning its first event')
      buffer += decoder.decode(chunk.value, { stream: true })
    }
    const line = buffer.slice(0, buffer.indexOf('\n\n')).split('\n').find(text => text.startsWith('data: '))
    return JSON.parse(line.slice(6))
  } finally {
    await stream.cancel()
  }
}

async function slowReaderEvidence() {
  const process = await launch(undefined, join(scratch, 'slow-reader.sqlite'))
  const { cursor } = await read(process, 'snapshot')
  const socket = await pauseSocket(process, cursor)
  let eventsProduced = 0
  let metrics
  const eventTime = Date.now() - 1000
  try {
    while (eventsProduced < 25_000 && !metrics?.overflowDisconnects) {
      const events = Array.from({ length: 100 }, (_, index) =>
        syntheticPick(`slow-reader-${eventsProduced + index}-${'x'.repeat(315)}`, eventTime))
      const result = await ingest(process, events)
      assert.equal(result.results.length, events.length)
      assert(result.results.every(entry => entry.status === 'accepted'), 'Slow-reader batch must commit in full')
      eventsProduced += events.length
      metrics = await read(process, 'metrics')
      assert(metrics.maxObservedQueueBytes <= metrics.maxQueueBytes, 'SSE queue exceeded its configured cap')
    }
    assert.equal(metrics.overflowDisconnects, 1, 'Paused TCP client did not reach the queue limit')
    assert.equal(metrics.activeClients, 0)
    assert(metrics.maxObservedQueueBytes > 0)
    assert.equal(metrics.retainedEvents, eventsProduced)
  } finally {
    socket.destroy()
  }
  const resumed = await firstResumedPick(process, cursor)
  assert.equal(resumed.type, 'pick')
  assert.deepEqual(resumed.previous, cursor)
  assert.equal(resumed.cursor.sequence, cursor.sequence + 1)
  await terminate(process, 'SIGTERM')
  return { eventsProduced, maximumQueueBytes: metrics.maxQueueBytes, peakObservedQueueBytes: metrics.maxObservedQueueBytes,
    overflowDisconnects: metrics.overflowDisconnects, retainedEvents: metrics.retainedEvents,
    recoveredFrom: cursor.sequence, firstResumedSequence: resumed.cursor.sequence }
}

try {
  const time = Date.now() - 1000
  const seed = syntheticPick('crash-seed', time)
  const uncommitted = syntheticPick('crash-uncommitted', time + 1)
  const committed = syntheticPick('crash-committed', time + 2)
  const seedPage = { token: 'seed-page', previousToken: null }
  const nextPage = { token: 'rollback-page', previousToken: seedPage.token }
  const finalPage = { token: 'ack-page', previousToken: nextPage.token }

  const original = await launch()
  const seedReceipt = await ingest(original, [seed], seedPage)
  assert.deepEqual(seedReceipt.results, [{ status: 'accepted', eventId: seed.eventID, sequence: 1 }])
  const { epoch } = seedReceipt.cursor
  await terminate(original, 'SIGKILL')

  const beforeCommit = await launch('before-commit')
  await verifyCut(beforeCommit, epoch, 1, seedPage.token, 'crash-seed')
  await inject(beforeCommit, 'before-commit', uncommitted, nextPage)

  const rollbackRecovery = await launch()
  await verifyCut(rollbackRecovery, epoch, 1, seedPage.token, 'crash-seed')
  const recoveredReceipt = await ingest(rollbackRecovery, [uncommitted], nextPage)
  assert.deepEqual(recoveredReceipt.results, [{ status: 'accepted', eventId: uncommitted.eventID, sequence: 2 }])
  await verifyCut(rollbackRecovery, epoch, 2, nextPage.token, 'crash-uncommitted')
  await terminate(rollbackRecovery, 'SIGTERM')

  const beforeAcknowledgement = await launch('before-acknowledgement')
  await verifyCut(beforeAcknowledgement, epoch, 2, nextPage.token, 'crash-uncommitted')
  await inject(beforeAcknowledgement, 'before-acknowledgement', committed, finalPage)

  const acknowledgementRecovery = await launch()
  await verifyCut(acknowledgementRecovery, epoch, 3, finalPage.token, 'crash-committed')
  const repeatedPage = await ingest(acknowledgementRecovery, [committed], finalPage)
  assert.deepEqual(repeatedPage.results, [{ status: 'accepted', eventId: committed.eventID, sequence: 3 }])
  assert.equal(repeatedPage.cursor.sequence, 3)
  const repeatedRecord = await ingest(acknowledgementRecovery, [committed])
  assert.deepEqual(repeatedRecord.results, [{ status: 'duplicate', eventId: committed.eventID, sequence: 3 }])
  const history = await read(acknowledgementRecovery, 'history?limit=10')
  assert.deepEqual(history.events.map(frame => frame.cursor.sequence), [1, 2, 3])
  assert.deepEqual(history.events.map(frame => frame.pick.eventId), [seed.eventID, uncommitted.eventID, committed.eventID])
  await terminate(acknowledgementRecovery, 'SIGTERM')

  const slowReader = verifySlowReader ? await slowReaderEvidence() : undefined
  assert.equal(await buildDigest(), buildSha256, 'Gateway entry changed during the verification')
  const evidence = {
    format: 1,
    node: process.version,
    buildSha256,
    storage: 'SQLite WAL on a fresh temporary local file',
    checks: {
      afterAcknowledgement: { signal: 'SIGKILL', committedHead: 1, recoveredHead: 1 },
      beforeCommit: { signal: 'SIGKILL', committedHead: 1, recoveredHead: 1, retryHead: 2 },
      afterCommitBeforeAcknowledgement: { signal: 'SIGKILL', committedHead: 3, recoveredHead: 3, retryHead: 3 },
    },
    sameEpoch: true,
    finalJournalSequences: history.events.map(frame => frame.cursor.sequence),
    ...(slowReader && { slowReader }),
  }
  await writeFile(join(reportDirectory, 'live-crash.json'), `${JSON.stringify(evidence, null, 2)}\n`, { flag: 'wx' })
  console.log('Verified live crash recovery before commit, after commit before acknowledgement, and after acknowledgement.')
  if (slowReader) console.log('Verified a paused TCP reader disconnected within the queue limit and resumed from disk.')
} finally {
  for (const { child, closed } of children) {
    if (child.exitCode === null && child.signalCode === null) child.kill('SIGKILL')
    await deadline(closed, 'Could not close a test gateway')
  }
  await rm(scratch, { recursive: true, force: true })
}
