import { once } from 'node:events'
import { mkdtemp, mkdir, readFile, rm, symlink, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { DatabaseSync } from 'node:sqlite'
import { afterEach, describe, expect, it } from 'vitest'
import { readLiveFrame, readLiveHistory, readLiveSnapshot, type LiveCursor } from '../app/src/contracts/live'
import { layoutContentHash } from '../app/src/contracts/validate-dataset'
import { readEvents, readFacility, writeEvents, type EpcisEventDocument } from '../app/src/contracts/warehouse'
import { createLiveGateway, type LiveGatewayOptions } from '../gateway/server'

const startTime = Date.UTC(2026, 11, 3, 10)
const reader = 'synthetic-reader-token'
const producer = 'synthetic-producer-token'
const readerB = 'second-synthetic-reader'
const producerB = 'second-synthetic-producer'
const marker = 'fixture-worker-marker-must-not-be-stored'

function facility(site: string) {
  const layout = {}
  return readFacility({
    version: '1.0.0', site, units: 'm', timeZone: 'UTC', privateNotes: marker,
    meta: {
      version: '1.0.0', facilityId: site, windowStart: startTime - 1000,
      windowEnd: startTime + 10000, focusStart: startTime, focusEnd: startTime + 10000,
      layout, layoutHash: layoutContentHash(layout), tickMs: 200,
      params: { speeds: {}, mast: {} }, encoding: 'identity', generatedAt: new Date(startTime).toISOString(),
    },
    master: {
      facility: { id: site, name: site, size: [10, 3, 10], zones: ['pick'] },
      locations: {
        A: { id: 'A', zone: 'pick', type: 'EACH_PICK', pos: [1, 0, 1] },
        B: { id: 'B', zone: 'pick', type: 'EACH_PICK', pos: [3, 0, 1] },
      },
      skus: { SKU: { id: 'SKU', name: 'Synthetic item', pickUnit: 'EACH' } },
      orders: {}, inventory: {}, loads: {}, trailers: {}, carriers: {},
      resources: { anonymousWorker: { id: 'anonymousWorker', name: marker } },
    },
  })
}

const site = facility('warehouse-a')
const anotherSite = facility('warehouse-b')

function pick(id: string, at: number, location = 'A', quantity = 1, source = site) {
  return writeEvents([{
    id, ts: at, type: 'PICK_CONFIRM', system: 'WMS', fromLoc: location,
    actorId: marker, refs: { sku: 'SKU' }, payload: { qty: quantity },
  }], source, at, 'a'.repeat(64)).epcisBody.eventList[0]
}

function offlinePicks(records: EpcisEventDocument['epcisBody']['eventList']) {
  const doc = writeEvents([], site, startTime, 'a'.repeat(64))
  const inOrder = records.map(record => ({
    record, event: readEvents({ ...doc, epcisBody: { eventList: [record] } }, site)[0],
  })).sort((a, b) => a.event.ts - b.event.ts || (a.event.id < b.event.id ? -1 : 1))
  const replay = readEvents({ ...doc, epcisBody: { eventList: inOrder.map(({ record }) => record) } }, site)
  const byFace = new Map(replay.map((event, index) => [event.fromLoc, {
    id: event.id, eventId: inOrder[index].record.eventID, eventTime: event.ts,
    location: event.fromLoc, quantity: event.payload?.qty, sku: event.refs.sku,
  }]))
  return [...byFace.values()].sort((a, b) => a.location!.localeCompare(b.location!))
}

function config(databasePath: string, now: () => number): LiveGatewayOptions {
  return {
    databasePath, now, pumpMs: 5, heartbeatMs: 30,
    sites: [{
      facility: site, sourceId: 'https://example.invalid/wms-a',
      readers: [{ token: reader, expiresAt: startTime + 10_000 }],
      producers: [{ token: producer, expiresAt: startTime + 10_000 }],
    }],
  }
}

const cleanup: Array<() => Promise<unknown>> = []
afterEach(async () => {
  while (cleanup.length) await cleanup.pop()!()
})

async function storage() {
  const directory = await mkdtemp(join(tmpdir(), 'twin-live-gateway-'))
  cleanup.push(() => rm(directory, { recursive: true, force: true }))
  return { directory, path: join(directory, 'live.sqlite') }
}

function auth(token: string) {
  return { Authorization: `Bearer ${token}` }
}

async function start(options: LiveGatewayOptions) {
  const gateway = createLiveGateway(options)
  cleanup.push(() => gateway.close())
  gateway.server.listen(0, '127.0.0.1')
  await once(gateway.server, 'listening')
  const address = gateway.server.address()
  if (!address || typeof address === 'string') throw new Error('Expected local test listener')

  function get(path: string, token = reader, siteId = site.site) {
    return fetch(`http://127.0.0.1:${address.port}/live/v1/sites/${siteId}/${path}`, {
      headers: auth(token), signal: AbortSignal.timeout(3000),
    })
  }
  function ingest(events: unknown[], progress?: { token?: string; previousToken?: string | null }, token = producer) {
    return fetch(`http://127.0.0.1:${address.port}/live/v1/sites/${site.site}/ingest`, {
      method: 'POST', headers: { ...auth(token), 'Content-Type': 'application/json' },
      body: JSON.stringify({ events, progress }), signal: AbortSignal.timeout(3000),
    })
  }
  async function snapshot(path = 'snapshot') {
    const response = await get(path)
    expect(response.status).toBe(200)
    return readLiveSnapshot(await response.json())
  }
  return { ...gateway, get, ingest, snapshot, base: `http://127.0.0.1:${address.port}` }
}

function query(cursor: LiveCursor, position: 'at' | 'after' | 'before') {
  return `${position}=${cursor.sequence}&epoch=${cursor.epoch}&revision=${cursor.revision}`
}

function frames(response: Response) {
  const stream = response.body!.getReader()
  const decoder = new TextDecoder()
  let pending = ''
  return {
    async next() {
      while (!pending.includes('\n\n')) {
        const chunk = await stream.read()
        if (chunk.done) return undefined
        pending += decoder.decode(chunk.value, { stream: true })
      }
      const end = pending.indexOf('\n\n')
      const raw = pending.slice(0, end).split('\n').find(line => line.startsWith('data: '))!.slice(6)
      pending = pending.slice(end + 2)
      return readLiveFrame(JSON.parse(raw))
    },
    close: () => stream.cancel(),
  }
}

describe('live gateway', () => {
  it('commits source progress and retry dispositions atomically across restarts', async () => {
    let clock = startTime
    const { path } = await storage()
    const options = config(path, () => clock)
    const first = await start(options)
    const initial = await first.snapshot()
    const original = pick('r-one', clock, 'A', 5)

    expect(initial.source.checkedAt).toBeNull()
    expect((await first.ingest([original], { token: 'first' })).status).toBe(400)
    const accepted = await first.ingest([original], { token: 'first', previousToken: null })
    expect(accepted.status).toBe(200)
    const receipt = await accepted.json()
    expect(receipt.results).toEqual([{ status: 'accepted', eventId: original.eventID, sequence: 1 }])
    expect(receipt.progressToken).toBe('first')
    const retry = await first.ingest([original], { token: 'first', previousToken: null })
    expect(await retry.json()).toEqual(receipt)
    const conflict = await first.ingest([pick('another', clock)], { token: 'first', previousToken: null })
    expect(conflict.status).toBe(409)

    clock += 100
    const [left, right] = await Promise.all([
      first.ingest([pick('left', clock)], { token: 'left', previousToken: 'first' }),
      first.ingest([pick('right', clock)], { token: 'right', previousToken: 'first' }),
    ])
    expect([left.status, right.status].sort()).toEqual([200, 409])
    const winner = await (left.status === 200 ? left : right).json()
    await first.close()

    const restarted = await start(options)
    expect(await (await restarted.get('progress', producer)).json()).toEqual({
      progressToken: winner.progressToken, cursor: winner.cursor,
    })
    const cut = await restarted.snapshot()
    expect(cut.cursor).toEqual(winner.cursor)
    expect(cut.cursor.epoch).toBe(initial.cursor.epoch)
    expect(cut.picks).toHaveLength(1)
    expect(cut.picks[0].id).toBe(winner.results[0].eventId.endsWith('left') ? 'left' : 'right')
    expect(cut.source.checkedAt).toBe(clock)

    const exactRetry = await restarted.ingest([original])
    expect((await exactRetry.json()).results).toEqual([{ status: 'duplicate', eventId: original.eventID, sequence: 1 }])
    expect((await restarted.snapshot()).cursor.sequence).toBe(2)
  })

  it('returns the original page cursor after newer unpaged observations and rejects misspelled progress', async () => {
    const { path } = await storage()
    const gateway = await start(config(path, () => startTime))
    const typo = await fetch(`${gateway.base}/live/v1/sites/${site.site}/ingest`, {
      method: 'POST', headers: { ...auth(producer), 'Content-Type': 'application/json' },
      body: JSON.stringify({ events: [], progress: { tokn: 'misspelled' } }),
    })
    expect(typo.status).toBe(400)
    expect((await gateway.snapshot()).source.checkedAt).toBeNull()

    const record = pick('paged', startTime)
    const progress = { token: 'immutable-page', previousToken: null }
    const first = await (await gateway.ingest([record], progress)).json()
    await gateway.ingest([pick('unpinned', startTime, 'B')])
    const repeated = await (await gateway.ingest([record], progress)).json()

    expect(repeated).toEqual(first)
    expect((await gateway.snapshot()).cursor.sequence).toBe(2)
  })

  it('preserves existing preview receipts and accepts the next source page after reopen', async () => {
    const { path } = await storage()
    const options = config(path, () => startTime)
    const gateway = await start(options)
    const record = pick('preview-pick', startTime)
    const progress = { token: 'preview-page', previousToken: null }
    const original = await (await gateway.ingest([record], progress)).json()
    await gateway.ingest([pick('preview-unpaged', startTime, 'B')])
    await gateway.close()
    const database = new DatabaseSync(path)
    try {
      database.prepare('UPDATE sites SET last_results = ? WHERE site = ?').run(JSON.stringify(original.results), site.site)
    } finally {
      database.close()
    }

    const reopened = await start(options)
    expect(await (await reopened.ingest([record], progress)).json()).toEqual(original)
    const next = await reopened.ingest([pick('after-preview', startTime)], { token: 'second-page', previousToken: 'preview-page' })
    expect(next.status).toBe(200)
    expect((await next.json()).cursor.sequence).toBe(3)
  })

  it('preserves receipt cuts and replay ID ordering as older rows compact', async () => {
    let clock = startTime
    const { path } = await storage()
    const gateway = await start({ ...config(path, () => clock), maxJournalEntries: 3, retentionMs: 1000 })
    const first = [pick('\uE000', clock), pick('\u{1F600}', clock)]
    await gateway.ingest(first, {})
    const atTwo = await gateway.snapshot()
    expect(atTwo.picks[0].id).toBe('\uE000')
    clock += 100
    const later = [pick('late', startTime - 50), pick('new-face', clock, 'B')]
    const records = [...first, ...later]
    await gateway.ingest(later, {})
    const current = await gateway.snapshot()
    expect(current).toMatchObject({ cursor: { sequence: 4 }, floor: { sequence: 1 }, receivedAt: clock })
    expect(current.picks.map(({ id }) => id)).toEqual(['\uE000', 'new-face'])
    const rewind = await gateway.snapshot(`snapshot?${query(atTwo.cursor, 'at')}`)
    expect(rewind).toMatchObject({ cursor: { sequence: 2 }, receivedAt: startTime, picks: atTwo.picks })
    const pinned = readLiveHistory(await (await gateway.get(`history?${query(atTwo.cursor, 'at')}`)).json())
    expect(pinned.cursor.sequence).toBe(2)
    expect(pinned.events.map(({ cursor }) => cursor.sequence)).toEqual([2])
    const page = readLiveHistory(await (await gateway.get(`history?${query(current.cursor, 'before')}&limit=2`)).json())
    expect(page.events.map(({ cursor }) => cursor.sequence)).toEqual([2, 3])
    for (let sequence = current.floor.sequence; sequence <= current.cursor.sequence; sequence += 1) {
      const snapshot = await gateway.snapshot(`snapshot?${query({ ...atTwo.cursor, sequence }, 'at')}`)
      expect(snapshot.picks.map(({ receivedAt: _, ...event }) => event))
        .toEqual(offlinePicks(records.slice(0, sequence)))
    }

    clock += 1500
    const compacted = await gateway.snapshot()
    expect(compacted.floor).toEqual(compacted.cursor)
    expect(compacted.picks).toEqual(current.picks)
    expect((await gateway.get(`snapshot?${query(atTwo.cursor, 'at')}`)).status).toBe(410)
    const retry = await gateway.ingest([pick('\uE000', startTime)])
    expect((await retry.json()).results[0].status).toBe('duplicate')
    expect((await gateway.snapshot()).cursor.sequence).toBe(4)
  })

  it('delivers consecutive SSE events, follows the journal, and ends expired grants', async () => {
    let clock = startTime
    const { path } = await storage()
    const gateway = await start({ ...config(path, () => clock), streamBatchSize: 1 })
    const starting = await gateway.snapshot()
    await gateway.ingest([pick('one', clock), pick('two', clock, 'B')], {})
    const response = await gateway.get(`events?${query(starting.cursor, 'after')}`)
    expect(response.headers.get('Content-Type')).toMatch(/^text\/event-stream/)
    const tail = frames(response)
    const first = await tail.next()
    const second = await tail.next()
    expect(first).toMatchObject({ type: 'pick', previous: starting.cursor, cursor: { sequence: 1 } })
    expect(second).toMatchObject({ type: 'pick', previous: { sequence: 1 }, cursor: { sequence: 2 } })
    expect(await tail.next()).toMatchObject({ type: 'status', serverTime: clock, source: { checkedAt: clock } })
    await tail.close()

    if (first?.type !== 'pick') throw new Error('Expected applied pick')
    const reconnected = frames(await gateway.get(`events?${query(first.cursor, 'after')}`))
    expect(await reconnected.next()).toEqual(second)
    expect(await reconnected.next()).toMatchObject({ type: 'status' })
    clock += 100
    await gateway.ingest([pick('three', clock)], {})
    let appended = await reconnected.next()
    while (appended?.type === 'status') appended = await reconnected.next()
    expect(appended).toMatchObject({ type: 'pick', previous: { sequence: 2 }, cursor: { sequence: 3 } })
    expect(await reconnected.next()).toMatchObject({ type: 'status', source: { checkedAt: clock } })
    clock = startTime + 10_000
    expect(await reconnected.next()).toBeUndefined()
    expect((await gateway.get('snapshot')).status).toBe(403)
  })

  it('enforces site and role grants and exposes only approved facility and static files', async () => {
    const { path, directory } = await storage()
    const staticDirectory = join(directory, 'static')
    await mkdir(join(staticDirectory, 'dataset', 'internal'), { recursive: true })
    await mkdir(join(staticDirectory, 'assets'), { recursive: true })
    await writeFile(join(staticDirectory, 'index.html'), '<h1>Twin</h1>')
    await writeFile(join(staticDirectory, 'signed-facility.json'), marker)
    await writeFile(join(staticDirectory, 'dataset', 'internal', 'facility.json'), marker)
    await writeFile(join(directory, 'internal.js'), marker)
    await symlink(join(directory, 'internal.js'), join(staticDirectory, 'assets', 'compiled-a.js'))
    const options = config(path, () => startTime)
    const gateway = await start({
      ...options, staticDirectory,
      sites: [...options.sites, {
        facility: anotherSite, sourceId: 'https://example.invalid/wms-b',
        readers: [{ token: readerB, expiresAt: startTime + 10_000 }],
        producers: [{ token: producerB, expiresAt: startTime + 10_000 }],
      }],
    })

    expect((await gateway.get('metrics', reader, anotherSite.site)).status).toBe(403)
    expect((await gateway.get('facility', producer)).status).toBe(403)
    expect((await gateway.ingest([], {}, reader)).status).toBe(403)
    expect((await gateway.get('snapshot', readerB, anotherSite.site)).status).toBe(200)
    expect((await fetch(`${gateway.base}/live/v1/sites/${site.site}/facility`)).status).toBe(401)
    const definition = await (await gateway.get('facility')).text()
    expect(definition).not.toContain(marker)
    expect(definition).toContain('"resources":{}')
    expect((await fetch(`${gateway.base}/`)).status).toBe(200)
    expect((await fetch(`${gateway.base}/signed-facility.json`)).status).toBe(404)
    expect((await fetch(`${gateway.base}/dataset/internal/facility.json`)).status).toBe(404)
    expect((await fetch(`${gateway.base}/assets/compiled-a.js`)).status).toBe(404)
  })

  it('quarantines corrections before deduplication and rebaselines into a new epoch', async () => {
    const { path } = await storage()
    const options = config(path, () => startTime)
    const gateway = await start(options)
    const original = pick('prior', startTime)
    await gateway.ingest([original], {})
    const correction = { ...original, errorDeclaration: { reason: marker } }
    const response = await gateway.ingest([correction], { token: 'needs-reconciliation', previousToken: null })
    expect((await response.json()).results).toEqual([{ status: 'quarantined', reason: 'unsupported-correction' }])
    const before = await gateway.snapshot()
    expect(before).toMatchObject({ cursor: { sequence: 1 }, source: { incomplete: true, reason: 'unsupported-correction' } })
    expect(before.picks.map(({ id }) => id)).toEqual(['prior'])
    for (const file of [path, `${path}-wal`]) expect((await readFile(file)).includes(marker)).toBe(false)
    await gateway.close()

    expect(() => createLiveGateway({ ...options, rebaseline: { site: site.site, events: [correction] } }))
      .toThrow('Rebaseline must contain unique, valid observations')
    const recovered = await start({ ...options, rebaseline: {
      site: site.site, events: [pick('reconciled', startTime - 48 * 60 * 60_000, 'B')], token: 'reconciled-page',
    } })
    const after = await recovered.snapshot()
    expect(after.cursor.epoch).not.toBe(before.cursor.epoch)
    expect(after.picks.map(({ id }) => id)).toEqual(['reconciled'])
    expect(after.source.incomplete).toBe(false)
    expect((await recovered.get(`events?${query(before.cursor, 'after')}`)).status).toBe(409)
  })

  it('rolls a rejected batch back and leaves the last durable position readable', async () => {
    const { path } = await storage()
    const options = { ...config(path, () => startTime), maxIdentityEntries: 1 }
    const gateway = await start(options)
    const failure = await gateway.ingest([pick('one', startTime), pick('two', startTime)], {
      token: 'must-not-advance', previousToken: null,
    })
    expect(failure.status).toBe(503)
    expect((await gateway.snapshot()).source.incomplete).toBe(true)
    expect(await (await gateway.get('progress', producer)).json()).toMatchObject({
      progressToken: null, cursor: { sequence: 0 },
    })
    await gateway.close()

    const restarted = await start(options)
    const snapshot = await restarted.snapshot()
    expect(snapshot.cursor.sequence).toBe(0)
    expect(snapshot.picks).toEqual([])
    expect((await restarted.ingest([pick('one', startTime)], { token: 'safe', previousToken: null })).status).toBe(200)
    expect((await restarted.snapshot()).picks.map(({ id }) => id)).toEqual(['one'])
  })

  it('disconnects when a client exceeds its write queue, leaving committed history resumable', async () => {
    const { path } = await storage()
    const gateway = await start({ ...config(path, () => startTime), maxQueueBytes: 100 })
    const initial = await gateway.snapshot()
    await gateway.ingest([pick('one', startTime)], {})
    const response = await gateway.get(`events?${query(initial.cursor, 'after')}`)
    await expect(response.text()).rejects.toThrow()
    const metrics = await (await gateway.get('metrics')).json()
    expect(metrics).toMatchObject({ overflowDisconnects: 1, activeClients: 0, retainedEvents: 1 })
    expect(metrics.maxObservedQueueBytes).toBeLessThanOrEqual(metrics.maxQueueBytes)
    expect((await gateway.snapshot()).picks[0].id).toBe('one')
  })
})
