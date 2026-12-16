import { readFacility, type FacilityDocument } from './warehouse.ts'

export { createLivePickReader } from './warehouse.ts'

export interface LiveCursor {
  site: string
  epoch: string
  revision: string
  sequence: number
}

export interface LivePick {
  id: string
  eventId: string
  location: string
  sku: string
  quantity: number
  eventTime: number
  receivedAt: number
}

export interface LiveSourceStatus {
  sourceId: string
  checkedAt: number | null
  staleAfterMs: number
  incomplete: boolean
  reason: string | null
}

export interface LiveSnapshot {
  version: 1
  projectionVersion: 1
  cursor: LiveCursor
  floor: LiveCursor
  source: LiveSourceStatus
  picks: LivePick[]
  receivedAt: number
}

export interface LiveFacility {
  version: 1
  site: string
  revision: string
  facility: FacilityDocument
}

export interface LivePickFrame {
  type: 'pick'
  cursor: LiveCursor
  previous: LiveCursor
  pick: LivePick
}

export interface LiveHistory {
  version: 1
  cursor: LiveCursor
  floor: LiveCursor
  events: LivePickFrame[]
}

export interface LiveStatusFrame {
  type: 'status'
  serverTime: number
  source: LiveSourceStatus
}

export interface LiveResetFrame {
  type: 'reset'
  reason: string
}

export type LiveFrame = LivePickFrame | LiveStatusFrame | LiveResetFrame

const object = (value: unknown): value is Record<string, unknown> =>
  value !== null && typeof value === 'object' && !Array.isArray(value)
const text = (value: unknown): value is string => typeof value === 'string' && value.length > 0
const natural = (value: unknown): value is number => typeof value === 'number' && Number.isSafeInteger(value) && value >= 0
const positive = (value: unknown): value is number => natural(value) && value > 0
const timestamp = (value: unknown): value is number =>
  typeof value === 'number' && Number.isSafeInteger(value) && Math.abs(value) <= 8_640_000_000_000_000

export function sameLiveStream(a: LiveCursor, b: LiveCursor): boolean {
  return a.site === b.site && a.epoch === b.epoch && a.revision === b.revision
}

export function compareLivePicks(a: LivePick, b: LivePick): number {
  return a.eventTime - b.eventTime || (a.id < b.id ? -1 : a.id > b.id ? 1 : 0)
}

export function readLiveCursor(value: unknown): LiveCursor {
  if (!object(value) || !text(value.site) || !text(value.epoch) || !text(value.revision) || !natural(value.sequence)) {
    throw new Error('Invalid live cursor')
  }
  const { site, epoch, revision, sequence } = value
  return { site, epoch, revision, sequence }
}

function readLivePick(value: unknown): LivePick {
  if (!object(value) || !text(value.id) || !text(value.eventId) || !text(value.location) || !text(value.sku) ||
    !positive(value.quantity) || !timestamp(value.eventTime) || !timestamp(value.receivedAt)) {
    throw new Error('Invalid live pick')
  }
  const { id, eventId, location, sku, quantity, eventTime, receivedAt } = value
  return { id, eventId, location, sku, quantity, eventTime, receivedAt }
}

function readSourceStatus(value: unknown): LiveSourceStatus {
  if (!object(value) || !text(value.sourceId) || (value.checkedAt !== null && !timestamp(value.checkedAt)) ||
    !positive(value.staleAfterMs) || typeof value.incomplete !== 'boolean' || (value.reason !== null && !text(value.reason))) {
    throw new Error('Invalid live source status')
  }
  const { sourceId, checkedAt, staleAfterMs, incomplete, reason } = value
  return { sourceId, checkedAt, staleAfterMs, incomplete, reason }
}

function readRange(value: Record<string, unknown>): { cursor: LiveCursor; floor: LiveCursor } {
  const cursor = readLiveCursor(value.cursor)
  const floor = readLiveCursor(value.floor)
  if (!sameLiveStream(cursor, floor) || floor.sequence > cursor.sequence) throw new Error('Invalid live rewind range')
  return { cursor, floor }
}

export function readLiveSnapshot(value: unknown): LiveSnapshot {
  if (!object(value) || value.version !== 1 || value.projectionVersion !== 1 || !Array.isArray(value.picks) || !timestamp(value.receivedAt)) {
    throw new Error('Invalid live snapshot')
  }
  const range = readRange(value)
  const picks = value.picks.map(readLivePick)
  if (new Set(picks.map(pick => pick.location)).size !== picks.length) throw new Error('Duplicate pick faces in live snapshot')
  return { version: 1, projectionVersion: 1, ...range, source: readSourceStatus(value.source), picks, receivedAt: value.receivedAt }
}

export function readLiveFacility(value: unknown): LiveFacility {
  if (!object(value) || value.version !== 1 || !text(value.site) || !text(value.revision)) throw new Error('Invalid live facility')
  const facility = readFacility(value.facility)
  if (facility.site !== value.site) throw new Error('Live facility site mismatch')
  return { version: 1, site: value.site, revision: value.revision, facility }
}

function readPickFrame(value: Record<string, unknown>): LivePickFrame {
  const cursor = readLiveCursor(value.cursor)
  const previous = readLiveCursor(value.previous)
  if (value.type !== 'pick' || !sameLiveStream(cursor, previous) || cursor.sequence !== previous.sequence + 1) {
    throw new Error('Invalid live event sequence')
  }
  return { type: 'pick', cursor, previous, pick: readLivePick(value.pick) }
}

export function readLiveHistory(value: unknown): LiveHistory {
  if (!object(value) || value.version !== 1 || !Array.isArray(value.events)) throw new Error('Invalid live history')
  const range = readRange(value)
  const events = value.events.map(event => {
    if (!object(event)) throw new Error('Invalid live pick frame')
    return readPickFrame(event)
  })
  for (const { cursor } of events) {
    if (!sameLiveStream(cursor, range.cursor) || cursor.sequence > range.cursor.sequence || cursor.sequence <= range.floor.sequence) {
      throw new Error('Live history outside the retained range')
    }
  }
  return { version: 1, ...range, events }
}

export function readLiveFrame(value: unknown): LiveFrame {
  if (!object(value)) throw new Error('Invalid live frame')
  switch (value.type) {
    case 'pick': return readPickFrame(value)
    case 'status':
      if (timestamp(value.serverTime)) return { type: 'status', serverTime: value.serverTime, source: readSourceStatus(value.source) }
      break
    case 'reset': if (text(value.reason)) return { type: 'reset', reason: value.reason }
  }
  throw new Error('Invalid live frame')
}
