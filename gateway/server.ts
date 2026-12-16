import { createHash, timingSafeEqual } from 'node:crypto'
import { realpathSync, statSync } from 'node:fs'
import { createServer, type IncomingMessage, type ServerResponse } from 'node:http'
import type { LiveCursor, LiveFrame } from '../app/src/contracts/live'
import { LiveRequestError, LiveStore, type LiveAccessGrant, type LiveStoreOptions, type SourceProgress } from './store'
import { createStaticHandler } from './static'

export interface LiveGatewayOptions extends LiveStoreOptions {
  staticDirectory?: string
  maxConnections?: number
  maxQueueBytes?: number
  maxClientsPerSite?: number
  heartbeatMs?: number
  pumpMs?: number
  streamBatchSize?: number
  maxBodyBytes?: number
  maxIngestBatch?: number
}

type Subscriber = {
  cursor: LiveCursor
  response: ServerResponse
  expiresAt: number
  lastStatusAt: number | null
  statusPending: boolean
}

type WriteStats = { maxObservedQueueBytes: number; overflowDisconnects: number }

const object = (value: unknown): value is Record<string, unknown> =>
  value !== null && typeof value === 'object' && !Array.isArray(value)
const authorizedHash = (token: string) => createHash('sha256').update(token).digest()

function authenticate(req: IncomingMessage, grants: readonly LiveAccessGrant[], now: number): LiveAccessGrant {
  const token = /^Bearer ([A-Za-z0-9._~+/-]{16,256})$/i.exec(req.headers.authorization ?? '')?.[1]
  if (!token) throw new LiveRequestError(401, 'bearer-authorization-required')
  const hash = authorizedHash(token)
  const grant = grants.find(candidate => timingSafeEqual(authorizedHash(candidate.token), hash))
  if (!grant || grant.expiresAt <= now) throw new LiveRequestError(403, 'site-access-denied')
  return grant
}

function positive(value: number, label: string): number {
  if (!Number.isSafeInteger(value) || value < 1) throw new Error(`Invalid ${label}`)
  return value
}

function naturalParameter(params: URLSearchParams, name: string): number | undefined {
  const values = params.getAll(name)
  if (values.length === 0) return undefined
  const raw = values[0]
  if (values.length > 1 || !/^(0|[1-9][0-9]*)$/.test(raw) || !Number.isSafeInteger(Number(raw))) {
    throw new LiveRequestError(400, 'invalid-sequence')
  }
  return Number(raw)
}

function cursorParameter(site: string, params: URLSearchParams, name: string): LiveCursor | undefined {
  const sequence = naturalParameter(params, name)
  if (sequence === undefined) return undefined
  const epoch = params.getAll('epoch')
  const revision = params.getAll('revision')
  if (epoch.length !== 1 || revision.length !== 1 || !epoch[0] || !revision[0]) {
    throw new LiveRequestError(400, 'cursor-identity-required')
  }
  return { site, epoch: epoch[0], revision: revision[0], sequence }
}

function json(res: ServerResponse, status: number, data: unknown) {
  const payload = JSON.stringify(data)
  res.writeHead(status, { 'Content-Type': 'application/json; charset=utf-8', 'Content-Length': Buffer.byteLength(payload) })
  res.end(payload)
}

async function readIngest(req: IncomingMessage, maxBytes: number, maxBatch: number) {
  if (!/^application\/json(?:\s*;|$)/i.test(req.headers['content-type'] ?? '')) {
    throw new LiveRequestError(415, 'json-required')
  }
  if (Number(req.headers['content-length']) > maxBytes) throw new LiveRequestError(413, 'ingress-limit')
  const chunks: Buffer[] = []
  let size = 0
  for await (const chunk of req.iterator({ destroyOnReturn: false })) {
    size += chunk.length
    if (size > maxBytes) throw new LiveRequestError(413, 'ingress-limit')
    chunks.push(chunk)
  }

  let body: unknown
  try {
    body = JSON.parse(Buffer.concat(chunks).toString('utf8'))
  } catch {
    throw new LiveRequestError(400, 'invalid-json')
  }
  if (!object(body) || !Array.isArray(body.events)) throw new LiveRequestError(400, 'events-array-required')
  if (Object.keys(body).some(key => key !== 'events' && key !== 'progress')) {
    throw new LiveRequestError(400, 'unknown-ingest-field')
  }
  if (body.events.length > maxBatch) throw new LiveRequestError(413, 'batch-limit')

  let progress: SourceProgress | undefined
  if (body.progress !== undefined) {
    if (!object(body.progress) || Object.keys(body.progress).some(key => key !== 'token' && key !== 'previousToken')) {
      throw new LiveRequestError(400, 'invalid-source-progress')
    }
    const token = body.progress.token
    const previousToken = body.progress.previousToken
    if (token === undefined) {
      if (previousToken !== undefined) throw new LiveRequestError(400, 'invalid-previous-source-token')
      progress = {}
    } else {
      if (typeof token !== 'string' || !token || token.length > 2048) {
        throw new LiveRequestError(400, 'invalid-source-token')
      }
      if (previousToken !== null && (typeof previousToken !== 'string' || !previousToken || previousToken.length > 2048)) {
        throw new LiveRequestError(400, 'invalid-previous-source-token')
      }
      progress = { token, previousToken }
    }
  }
  return { events: body.events as unknown[], progress }
}

export function createLiveGateway(options: LiveGatewayOptions) {
  const maxQueueBytes = positive(options.maxQueueBytes ?? 256 * 1024, 'stream queue capacity')
  const maxClientsPerSite = positive(options.maxClientsPerSite ?? 32, 'stream client limit')
  const heartbeatMs = positive(options.heartbeatMs ?? 5000, 'heartbeat interval')
  const pumpMs = positive(options.pumpMs ?? 100, 'stream poll interval')
  const streamBatchSize = positive(options.streamBatchSize ?? 64, 'stream batch size')
  const maxBodyBytes = positive(options.maxBodyBytes ?? 512 * 1024, 'ingress capacity')
  const maxIngestBatch = positive(options.maxIngestBatch ?? 100, 'ingress batch limit')
  const maxConnections = positive(options.maxConnections ?? 128, 'connection limit')
  const root = options.staticDirectory ? realpathSync(options.staticDirectory) : undefined
  if (root && !statSync(root).isDirectory()) throw new Error('Live static path must name a directory')
  const serveStatic = root ? createStaticHandler(root) : undefined
  const store = new LiveStore(options)
  const subscribers = new Set<Subscriber>()
  const stats = new Map(options.sites.map(({ facility }) => [facility.site, {
    maxObservedQueueBytes: 0, overflowDisconnects: 0,
  } satisfies WriteStats]))
  let closing: Promise<void> | undefined

  function stop(subscriber: Subscriber, immediate = false) {
    subscribers.delete(subscriber)
    if (immediate) subscriber.response.destroy()
    else subscriber.response.end()
  }

  function send(subscriber: Subscriber, frame: LiveFrame, now: number): boolean {
    const { response } = subscriber
    if (response.destroyed || response.writableEnded || subscriber.expiresAt <= now) {
      stop(subscriber, response.writableLength > 0)
      return false
    }
    const id = frame.type === 'pick' ? `id: ${frame.cursor.sequence}\n` : ''
    const message = `${id}data: ${JSON.stringify(frame)}\n\n`
    const siteStats = stats.get(subscriber.cursor.site)!
    if (response.writableLength + Buffer.byteLength(message) + 16 > maxQueueBytes) {
      siteStats.overflowDisconnects += 1
      stop(subscriber, true)
      return false
    }
    response.write(message)
    siteStats.maxObservedQueueBytes = Math.max(siteStats.maxObservedQueueBytes, response.writableLength)
    return true
  }

  function pump(subscriber: Subscriber, now: number, refreshStatus = false) {
    if (subscriber.expiresAt <= now) {
      stop(subscriber, subscriber.response.writableLength > 0)
      return
    }
    try {
      subscriber.statusPending ||= refreshStatus
      const batch = store.tail(subscriber.cursor.site, subscriber.cursor, streamBatchSize)
      for (const frame of batch.events) {
        if (!send(subscriber, frame, now)) return
        subscriber.cursor = frame.cursor
      }
      if (subscriber.cursor.sequence === batch.head &&
          (subscriber.statusPending || subscriber.lastStatusAt === null || now - subscriber.lastStatusAt >= heartbeatMs)) {
        if (send(subscriber, { type: 'status', serverTime: now, source: batch.source }, now)) {
          subscriber.lastStatusAt = now
          subscriber.statusPending = false
        }
      }
    } catch (error) {
      const reason = error instanceof LiveRequestError ? error.reason : 'storage-unavailable'
      send(subscriber, { type: 'reset', reason }, now)
      stop(subscriber)
    }
  }

  async function route(req: IncomingMessage, res: ServerResponse) {
    res.setHeader('Cache-Control', 'no-store')
    res.setHeader('X-Content-Type-Options', 'nosniff')
    res.setHeader('Referrer-Policy', 'no-referrer')
    const url = new URL(req.url ?? '/', 'http://127.0.0.1')
    const match = /^\/live\/v1\/sites\/([^/]+)\/(facility|snapshot|history|events|ingest|progress|metrics)$/.exec(url.pathname)
    if (!match) {
      if (serveStatic && !url.pathname.startsWith('/live/') && await serveStatic(decodeURIComponent(url.pathname), req, res)) return
      throw new LiveRequestError(404, 'route-not-found')
    }
    const site = decodeURIComponent(match[1])
    const endpoint = match[2]
    const producer = endpoint === 'ingest' || endpoint === 'progress'
    const grant = authenticate(req, store.grants(site, producer ? 'producer' : 'reader'), store.now())
    if (req.method !== (endpoint === 'ingest' ? 'POST' : 'GET')) {
      throw new LiveRequestError(405, 'method-not-allowed')
    }

    switch (endpoint) {
      case 'facility':
        json(res, 200, store.facility(site))
        return
      case 'snapshot':
        json(res, 200, store.snapshot(site, cursorParameter(site, url.searchParams, 'at')))
        return
      case 'history': {
        const limit = naturalParameter(url.searchParams, 'limit') ?? 100
        if (limit < 1 || limit > 200) throw new LiveRequestError(400, 'history-limit')
        const before = cursorParameter(site, url.searchParams, 'before')
        const at = cursorParameter(site, url.searchParams, 'at')
        json(res, 200, store.history(site, before, limit, at))
        return
      }
      case 'progress':
        json(res, 200, store.progress(site))
        return
      case 'metrics': {
        const clients = [...subscribers].filter(subscriber => subscriber.cursor.site === site)
        json(res, 200, {
          ...store.metrics(site), ...stats.get(site), activeClients: clients.length, maxQueueBytes,
          currentQueueBytes: clients.reduce((bytes, client) => bytes + client.response.writableLength, 0),
        })
        return
      }
      case 'ingest': {
        const { events, progress } = await readIngest(req, maxBodyBytes, maxIngestBatch)
        if (grant.expiresAt <= store.now()) throw new LiveRequestError(403, 'site-access-denied')
        const receipt = store.ingest(site, events, progress)
        json(res, 200, receipt)
        for (const subscriber of subscribers) {
          if (subscriber.cursor.site === site) pump(subscriber, store.now(), progress !== undefined ||
            receipt.results.some(result => result.status === 'quarantined'))
        }
        return
      }
      case 'events': {
        const cursor = cursorParameter(site, url.searchParams, 'after')
        if (!cursor) throw new LiveRequestError(400, 'resume-cursor-required')
        const clients = [...subscribers].filter(subscriber => subscriber.cursor.site === site).length
        if (clients >= maxClientsPerSite) throw new LiveRequestError(503, 'stream-client-limit')
        store.maintain(site)
        store.tail(site, cursor, 1)
        const subscriber: Subscriber = { cursor, response: res, expiresAt: grant.expiresAt, lastStatusAt: null, statusPending: true }
        res.on('close', () => subscribers.delete(subscriber))
        subscribers.add(subscriber)
        res.writeHead(200, {
          'Content-Type': 'text/event-stream; charset=utf-8',
          'Cache-Control': 'no-cache, no-store, no-transform', 'X-Accel-Buffering': 'no',
        })
        res.flushHeaders()
        pump(subscriber, store.now())
        return
      }
    }
  }

  const server = createServer((req, res) => {
    void route(req, res).catch((error: unknown) => {
      if (res.headersSent || res.destroyed) {
        res.destroy()
        return
      }
      const status = error instanceof LiveRequestError ? error.status : error instanceof URIError ? 400 : 500
      const reason = error instanceof LiveRequestError ? error.reason : status === 400 ? 'invalid-route' : 'gateway-error'
      if (status === 401) res.setHeader('WWW-Authenticate', 'Bearer')
      if (status === 413) res.setHeader('Connection', 'close')
      json(res, status, { reason })
    })
  })
  server.headersTimeout = 10_000
  server.requestTimeout = 20_000
  server.maxConnections = maxConnections

  const timer = setInterval(() => {
    const sites = new Set([...subscribers].map(subscriber => subscriber.cursor.site))
    for (const site of sites) store.maintain(site)
    const now = store.now()
    for (const subscriber of subscribers) pump(subscriber, now)
  }, pumpMs)
  timer.unref()

  return {
    server,
    close(): Promise<void> {
      if (closing) return closing
      clearInterval(timer)
      for (const subscriber of subscribers) stop(subscriber, true)
      closing = new Promise((resolve, reject) => {
        server.close(error => {
          store.close()
          if (error && (error as NodeJS.ErrnoException).code !== 'ERR_SERVER_NOT_RUNNING') reject(error)
          else resolve()
        })
        server.closeAllConnections()
      })
      return closing
    },
  }
}
