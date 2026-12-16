import { compareLivePicks, sameLiveStream, type LiveCursor, type LiveFacility, type LivePick, type LivePickFrame, type LiveSnapshot, type LiveSourceStatus } from '../contracts/live'
import { LiveFrameError, LiveRequestError, type LiveSource } from '../datasource/LiveSource'

type Connection = 'connecting' | 'catching-up' | 'connected' | 'disconnected' | 'authorization-required'

export interface LiveCut {
  cursor: LiveCursor
  floor: LiveCursor
  receivedAt: number
  picks: ReadonlyMap<string, LivePick>
}

export interface LiveView {
  connection: Connection
  cut: LiveCut | null
  facility: LiveFacility | null
  source: LiveSourceStatus | null
  sourceClock: { serverTime: number; receivedAt: number } | null
  lastApplied: LivePick | null
  appliedCount: number
  coalescedCount: number
}

type DraftCut = Omit<LiveCut, 'picks'> & { picks: Map<string, LivePick> }

export const startingLiveView: LiveView = {
  connection: 'connecting', cut: null, facility: null, source: null, sourceClock: null,
  lastApplied: null, appliedCount: 0, coalescedCount: 0,
}

function validatePick(pick: LivePick, facility: LiveFacility): void {
  const { locations, skus } = facility.facility.master
  if (!Object.prototype.hasOwnProperty.call(locations, pick.location) ||
    !Object.prototype.hasOwnProperty.call(skus, pick.sku)) {
    throw new Error('Live pick is outside the active facility revision')
  }
}

export function liveCut(snapshot: LiveSnapshot, facility: LiveFacility): DraftCut {
  const { cursor, floor, picks, receivedAt } = snapshot
  if (cursor.site !== facility.site || cursor.revision !== facility.revision) {
    throw new Error('Live snapshot and facility revision differ')
  }
  const byFace = new Map<string, LivePick>()
  for (const pick of picks) {
    validatePick(pick, facility)
    byFace.set(pick.location, pick)
  }
  return { cursor, floor, receivedAt, picks: byFace }
}

export function applyLivePick(cut: DraftCut, frame: LivePickFrame, facility: LiveFacility): boolean {
  if (!sameLiveStream(frame.cursor, cut.cursor)) throw new Error('Live event is from a different stream')
  if (frame.cursor.sequence <= cut.cursor.sequence) return false
  if (!sameLiveStream(frame.previous, cut.cursor) || frame.previous.sequence !== cut.cursor.sequence ||
    frame.cursor.sequence !== cut.cursor.sequence + 1) throw new Error('Live event cursor gap')
  validatePick(frame.pick, facility)
  const previous = cut.picks.get(frame.pick.location)
  if (!previous || compareLivePicks(frame.pick, previous) > 0) cut.picks.set(frame.pick.location, frame.pick)
  cut.receivedAt = frame.pick.receivedAt
  cut.cursor = frame.cursor
  return true
}

export function feedStatus(view: LiveView, now: number): string {
  if (view.connection === 'authorization-required') return 'Authorization required'
  if (view.connection === 'disconnected') return 'Disconnected'
  if (view.connection !== 'connected') return 'Catching up'
  const { source, sourceClock } = view
  if (source?.incomplete) return 'Stale'
  if (!source || source.checkedAt === null || !sourceClock) return 'Freshness unknown'
  const ageAtReceipt = Math.max(0, sourceClock.serverTime - source.checkedAt)
  const remaining = source.staleAfterMs - ageAtReceipt
  return remaining < 0 || now > sourceClock.receivedAt + remaining ? 'Stale' : 'Live'
}

const retry = (signal: AbortSignal, ms: number) => new Promise<void>((resolve) => {
  if (signal.aborted) return resolve()
  const stop = () => {
    clearTimeout(timer)
    signal.removeEventListener('abort', stop)
    resolve()
  }
  const timer = setTimeout(stop, ms)
  signal.addEventListener('abort', stop, { once: true })
})

export async function monitorLive(
  input: LiveSource,
  signal: AbortSignal,
  onView: (view: LiveView) => void,
  retryMs = 1_000,
): Promise<void> {
  let cut: DraftCut | null = null
  let facility: LiveFacility | null = null
  let source: LiveSourceStatus | null = null
  let sourceClock: LiveView['sourceClock'] = null
  let lastApplied: LivePick | null = null
  let connection: Connection = 'connecting'
  let appliedCount = 0
  let coalescedCount = 0
  let pending = 0
  let publishTimer: ReturnType<typeof setTimeout> | undefined
  let refresh = true
  let failedApplicationAt: number | undefined

  const publish = () => {
    clearTimeout(publishTimer)
    publishTimer = undefined
    if (signal.aborted) return
    coalescedCount += Math.max(0, pending - 1)
    pending = 0
    const publishedCut = cut && { ...cut, picks: new Map(cut.picks) }
    onView({ connection, cut: publishedCut, facility, source, sourceClock, lastApplied, appliedCount, coalescedCount })
  }

  try {
    while (!signal.aborted) {
      try {
        connection = cut ? 'catching-up' : 'connecting'
        publish()
        if (refresh || !cut || !facility) {
          const snapshot = await input.snapshot(signal)
          const nextFacility = await input.facility(signal)
          cut = liveCut(snapshot, nextFacility)
          facility = nextFacility
          source = snapshot.source
          sourceClock = null
          lastApplied = null
          failedApplicationAt = undefined
          refresh = false
          publish()
        }
        for await (const frame of input.follow(signal, cut.cursor)) {
          if (signal.aborted) return
          if (frame.type === 'reset') {
            refresh = true
            break
          }
          if (frame.type === 'status') {
            if (source && source.sourceId !== frame.source.sourceId) {
              refresh = true
              break
            }
            source = frame.source
            sourceClock = { serverTime: frame.serverTime, receivedAt: performance.now() }
            if (connection !== 'connected') {
              connection = 'connected'
              publish()
            } else {
              publishTimer ??= setTimeout(publish, 16)
            }
            continue
          }
          try {
            if (!applyLivePick(cut, frame, facility)) continue
          } catch { throw new LiveFrameError('Cannot apply live event') }
          failedApplicationAt = undefined
          lastApplied = frame.pick
          appliedCount += 1
          pending += 1
          publishTimer ??= setTimeout(publish, 16)
        }
      } catch (error) {
        if (error instanceof LiveFrameError && cut) {
          refresh = failedApplicationAt === cut.cursor.sequence
          failedApplicationAt = cut.cursor.sequence
        }
        if (error instanceof LiveRequestError) {
          if (error.status === 401 || error.status === 403) {
            connection = 'authorization-required'
            cut = facility = source = sourceClock = lastApplied = null
            publish()
            return
          }
          if (error.status === 409 || error.status === 410) refresh = true
        }
      }
      connection = refresh && cut ? 'catching-up' : 'disconnected'
      publish()
      await retry(signal, retryMs)
    }
  } finally {
    clearTimeout(publishTimer)
  }
}
