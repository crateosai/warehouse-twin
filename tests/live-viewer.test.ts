import { describe, expect, it, vi } from 'vitest'
import { readLiveFacility, type LiveCursor, type LiveFrame, type LivePickFrame, type LiveSnapshot } from '../app/src/contracts/live'
import { HttpLiveSource, LiveFrameError, LiveRequestError, type LiveSource } from '../app/src/datasource/LiveSource'
import { feedStatus, monitorLive } from '../app/src/live/session'

const facility = readLiveFacility({
  version: 1, site: 'DC-TEST', revision: 'r1',
  facility: {
    version: '1.0.0', site: 'DC-TEST', units: 'm',
    master: {
      facility: { id: 'DC-TEST', name: 'Synthetic test', size: [40, 8, 60], zones: ['CASE'] },
      locations: { A1: { id: 'A1', type: 'CASE_PICK', zone: 'CASE', pos: [10, 0, 20] } },
      inventory: {}, orders: {}, resources: {}, loads: {}, trailers: {}, skus: { SKU: {} },
    },
    meta: {
      facilityId: 'DC-TEST', version: 'test', windowStart: 0, windowEnd: 1_000, focusStart: 0, focusEnd: 1_000,
      tickMs: 10, generatedAt: '1970-01-01T00:00:00Z', layout: {}, layoutHash: 'test',
      params: { speeds: {}, mast: {} }, encoding: 'identity',
    },
  },
})
const cursor = (sequence: number, epoch = 'e1'): LiveCursor => ({ site: 'DC-TEST', revision: 'r1', epoch, sequence })
const sourceStatus = { sourceId: 'WMS', checkedAt: 40, staleAfterMs: 20, incomplete: false, reason: null }
const snapshot: LiveSnapshot = {
  version: 1, projectionVersion: 1, cursor: cursor(0), floor: cursor(0), source: sourceStatus, picks: [], receivedAt: 0,
}

function pick(sequence: number, at: number, options: Partial<LivePickFrame['pick']> = {}): LivePickFrame {
  return {
    type: 'pick', cursor: cursor(sequence), previous: cursor(sequence - 1),
    pick: { id: `e-${sequence}`, eventId: `urn:test:e-${sequence}`, quantity: 1, sku: 'SKU', location: 'A1', eventTime: at, receivedAt: 100 + sequence, ...options },
  }
}

function sse(chunks: string[]): Response {
  return new Response(new ReadableStream({
    start(controller) {
      for (const chunk of chunks) controller.enqueue(new TextEncoder().encode(chunk))
      controller.close()
    },
  }), { headers: { 'Content-Type': 'text/event-stream; charset=UTF-8' } })
}

async function collect(frames: AsyncIterable<LiveFrame>): Promise<LiveFrame[]> {
  const received: LiveFrame[] = []
  for await (const frame of frames) received.push(frame)
  return received
}

describe('browser live source', () => {
  it('calls default fetch with its browser global receiver', async () => {
    const browserFetch = function (this: typeof globalThis) {
      expect(this).toBe(globalThis)
      return Promise.resolve(Response.json(snapshot))
    }
    vi.stubGlobal('fetch', browserFetch)
    try {
      await expect(new HttpLiveSource('DC-TEST', 'reader-secret').snapshot(new AbortController().signal)).resolves.toEqual(snapshot)
    } finally {
      vi.unstubAllGlobals()
    }
  })

  it('uses the applied cursor and joins split SSE and multiline data without applying an unfinished frame', async () => {
    const reset = { type: 'reset', reason: 'test reset' } as const
    const event = pick(8, 30)
    const request = vi.fn<typeof fetch>().mockResolvedValue(sse([
      ': keepalive\r', '\nid: 8\r\nda', `ta: ${JSON.stringify(event)}\r\n\r`,
      '\ndata: {"type":"reset",\n', 'data: "reason":"test reset"}\n\n',
      'data: {"type":"reset","reason":"unfinished"}\n',
    ]))
    const source = new HttpLiveSource('DC-TEST', 'reader-secret', request)
    await expect(collect(source.follow(new AbortController().signal, cursor(7)))).resolves.toEqual([event, reset])
    const [url, options] = request.mock.calls[0]
    expect(url).toBe('/live/v1/sites/DC-TEST/events?epoch=e1&revision=r1&after=7')
    expect(options).toMatchObject({ cache: 'no-store', redirect: 'error', headers: { Authorization: 'Bearer reader-secret' } })
  })

  it('halts on a malformed frame and refuses a rewind cut from another site', async () => {
    const request = vi.fn<typeof fetch>()
      .mockResolvedValueOnce(sse(['data: {"type":"unknown"}\n\n']))
      .mockResolvedValueOnce(Response.json({ ...snapshot, cursor: { ...cursor(0), site: 'DC-OTHER' }, floor: { ...cursor(0), site: 'DC-OTHER' } }))
    const source = new HttpLiveSource('DC-TEST', 'reader-secret', request)
    const { signal } = new AbortController()
    await expect(collect(source.follow(signal, cursor(0)))).rejects.toBeInstanceOf(LiveFrameError)
    await expect(source.snapshot(signal, cursor(0))).rejects.toThrow('Unexpected live snapshot cursor')
  })

  it('pins history to an exact retained cut and pages before an earlier receipt', async () => {
    const request = vi.fn<typeof fetch>()
      .mockResolvedValueOnce(Response.json({ version: 1, cursor: cursor(2), floor: cursor(0), events: [pick(1, 20), pick(2, 30)] }))
      .mockResolvedValueOnce(Response.json({ version: 1, cursor: cursor(2), floor: cursor(0), events: [pick(1, 20)] }))
      .mockResolvedValueOnce(Response.json({ version: 1, cursor: cursor(3), floor: cursor(0), events: [] }))
    const source = new HttpLiveSource('DC-TEST', 'reader-secret', request)
    const { signal } = new AbortController()
    await expect(source.history(signal, cursor(2), 20)).resolves.toMatchObject({ cursor: cursor(2), events: [pick(1, 20), pick(2, 30)] })
    await expect(source.history(signal, cursor(2), 20, 2)).resolves.toMatchObject({ cursor: cursor(2), events: [pick(1, 20)] })
    await expect(source.history(signal, cursor(2), 20)).rejects.toThrow('Unexpected live history page')
    expect(request.mock.calls.map(([url]) => url)).toEqual([
      '/live/v1/sites/DC-TEST/history?epoch=e1&revision=r1&at=2&limit=20',
      '/live/v1/sites/DC-TEST/history?epoch=e1&revision=r1&at=2&limit=20&before=2',
      '/live/v1/sites/DC-TEST/history?epoch=e1&revision=r1&at=2&limit=20',
    ])
  })
})

describe('live viewer session', () => {
  it('recovers an unapplied gap, ignores duplicate receipts, and keeps a newer observation when a late pick arrives', async () => {
    const signal = new AbortController()
    const resumes: number[] = []
    const source: LiveSource = {
      facility: async () => facility,
      snapshot: async () => snapshot,
      history: async () => { throw new Error('unexpected history call') },
      async *follow(_signal, after) {
        resumes.push(after.sequence)
        if (after.sequence === 0) {
          yield pick(1, 70)
          yield pick(3, 71)
        } else {
          yield pick(1, 70)
          yield pick(2, 50)
          yield { type: 'status', serverTime: 48, source: sourceStatus }
        }
      },
    }
    const lastView = vi.fn()
    await monitorLive(source, signal.signal, view => {
      lastView(view)
      if (view.connection === 'connected' && view.cut?.cursor.sequence === 2) signal.abort()
    }, 0)
    expect(resumes).toEqual([0, 1])
    const view = lastView.mock.lastCall?.[0]
    expect(view.appliedCount).toBe(2)
    expect(view.cut.picks.get('A1').eventTime).toBe(70)
    expect(view.lastApplied.eventTime).toBe(50)
    const arrival = view.sourceClock.receivedAt
    expect(feedStatus(view, arrival + 13)).toBe('Stale')
    expect(feedStatus(view, arrival + 12)).toBe('Live')
    const fractional = { ...view, sourceClock: { serverTime: 48, receivedAt: 20.001 } }
    const deadline = fractional.sourceClock.receivedAt + 12
    expect(feedStatus(fractional, deadline)).toBe('Live')
    expect(feedStatus(fractional, deadline + 0.001)).toBe('Stale')
    expect(feedStatus({ ...view, source: { ...sourceStatus, checkedAt: null } }, arrival)).toBe('Freshness unknown')
    expect(feedStatus({ ...view, source: { ...sourceStatus, incomplete: true } }, arrival)).toBe('Stale')
  })

  it('discards protected data when the next stream requires reader authorization', async () => {
    const source: LiveSource = {
      facility: async () => facility,
      snapshot: async () => ({ ...snapshot, picks: [pick(1, 50).pick] }),
      history: async () => { throw new Error('unexpected history call') },
      follow: () => ({ [Symbol.asyncIterator]: () => ({ next: async () => { throw new LiveRequestError(401) } }) }),
    }
    const publish = vi.fn()
    await monitorLive(source, new AbortController().signal, publish, 0)
    expect(publish).toHaveBeenLastCalledWith(expect.objectContaining({
      connection: 'authorization-required', facility: null, cut: null, lastApplied: null,
    }))
  })
})
