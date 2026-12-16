import {
  readLiveFacility, readLiveFrame, readLiveHistory, readLiveSnapshot, sameLiveStream,
  type LiveCursor, type LiveFacility, type LiveFrame, type LiveHistory, type LiveSnapshot,
} from '../contracts/live'

export class LiveRequestError extends Error {
  constructor(readonly status: number) {
    super(`Live gateway returned HTTP ${status}`)
  }
}

export class LiveFrameError extends Error {}

export interface LiveSource {
  facility(signal: AbortSignal): Promise<LiveFacility>
  snapshot(signal: AbortSignal, at?: LiveCursor): Promise<LiveSnapshot>
  history(signal: AbortSignal, at: LiveCursor, limit: number, before?: number): Promise<LiveHistory>
  follow(signal: AbortSignal, after: LiveCursor): AsyncIterable<LiveFrame>
}

const STREAM_INACTIVITY_MS = 45_000
const FRAME_LIMIT = 128 * 1024

function cursorQuery(cursor: LiveCursor, field: 'at' | 'before' | 'after'): URLSearchParams {
  return new URLSearchParams({ epoch: cursor.epoch, revision: cursor.revision, [field]: String(cursor.sequence) })
}

export class HttpLiveSource implements LiveSource {
  private readonly base: string

  constructor(
    private readonly site: string,
    private readonly token: string,
    private readonly request: typeof fetch = (input, init) => globalThis.fetch(input, init),
  ) {
    this.base = `/live/v1/sites/${encodeURIComponent(site)}`
  }

  private async read(path: string, signal: AbortSignal, accept = 'application/json'): Promise<Response> {
    const response = await this.request(`${this.base}${path}`, {
      signal, cache: 'no-store', redirect: 'error',
      headers: { Authorization: `Bearer ${this.token}`, Accept: accept },
    })
    if (!response.ok) {
      await response.body?.cancel()
      throw new LiveRequestError(response.status)
    }
    return response
  }

  async facility(signal: AbortSignal): Promise<LiveFacility> {
    const facility = readLiveFacility(await (await this.read('/facility', signal)).json())
    if (facility.site !== this.site) throw new Error('Unexpected live facility')
    return facility
  }

  async snapshot(signal: AbortSignal, at?: LiveCursor): Promise<LiveSnapshot> {
    const path = at ? `/snapshot?${cursorQuery(at, 'at')}` : '/snapshot'
    const snapshot = readLiveSnapshot(await (await this.read(path, signal)).json())
    if (snapshot.cursor.site !== this.site || (at && (!sameLiveStream(snapshot.cursor, at) || snapshot.cursor.sequence !== at.sequence))) {
      throw new Error('Unexpected live snapshot cursor')
    }
    return snapshot
  }

  async history(signal: AbortSignal, at: LiveCursor, limit: number, before?: number): Promise<LiveHistory> {
    const query = cursorQuery(at, 'at')
    query.set('limit', String(limit))
    if (before !== undefined) query.set('before', String(before))
    const history = readLiveHistory(await (await this.read(`/history?${query}`, signal)).json())
    if (!sameLiveStream(history.cursor, at) || history.cursor.sequence !== at.sequence || history.events.length > limit ||
      (before !== undefined && history.events.some(frame => frame.cursor.sequence >= before))) {
      throw new Error('Unexpected live history page')
    }
    return history
  }

  async *follow(signal: AbortSignal, after: LiveCursor): AsyncGenerator<LiveFrame> {
    const stream = new AbortController()
    const abort = () => stream.abort(signal.reason)
    if (signal.aborted) abort()
    signal.addEventListener('abort', abort, { once: true })
    let timeout = setTimeout(() => stream.abort(), STREAM_INACTIVITY_MS)
    const touch = () => {
      clearTimeout(timeout)
      timeout = setTimeout(() => stream.abort(), STREAM_INACTIVITY_MS)
    }

    try {
      const response = await this.read(`/events?${cursorQuery(after, 'after')}`, stream.signal, 'text/event-stream')
      if (!response.body || !/^text\/event-stream\s*(;|$)/i.test(response.headers.get('content-type') ?? '')) {
        await response.body?.cancel()
        throw new Error('Expected a live event stream')
      }
      for await (const data of eventData(response.body, touch)) {
        let frame: LiveFrame
        try { frame = readLiveFrame(JSON.parse(data)) }
        catch { throw new LiveFrameError('Invalid live stream frame') }
        yield frame
      }
    } finally {
      clearTimeout(timeout)
      signal.removeEventListener('abort', abort)
      stream.abort()
    }
  }
}

async function* eventData(body: ReadableStream<Uint8Array>, touch: () => void): AsyncGenerator<string> {
  const reader = body.getReader()
  const decoder = new TextDecoder('utf-8', { fatal: true })
  let buffer = ''
  let fields: string[] = []
  let size = 0
  let swallowLf = false

  try {
    for (;;) {
      const { done, value } = await reader.read()
      if (done) break
      touch()
      let chunk = decoder.decode(value, { stream: true })
      if (!chunk) continue
      if (swallowLf && chunk.startsWith('\n')) chunk = chunk.slice(1)
      swallowLf = chunk.endsWith('\r')
      buffer += chunk
      let start = 0
      for (const ending of buffer.matchAll(/\r\n|\r|\n/g)) {
        const line = buffer.slice(start, ending.index)
        start = ending.index + ending[0].length
        if (line.length > FRAME_LIMIT) throw new LiveFrameError('Live event is too large')
        if (line === '') {
          if (fields.length) yield fields.join('\n')
          fields = []
          size = 0
        } else if (line === 'data' || line.startsWith('data:')) {
          const field = line.slice(line.startsWith('data: ') ? 6 : 5)
          size += field.length + 1
          if (size > FRAME_LIMIT) throw new LiveFrameError('Live event is too large')
          fields.push(field)
        }
      }
      buffer = buffer.slice(start)
      if (buffer.length > FRAME_LIMIT) throw new LiveFrameError('Live event is too large')
    }
  } finally {
    try { await reader.cancel() } catch { /* The stream can already be aborted. */ }
    reader.releaseLock()
  }
}
