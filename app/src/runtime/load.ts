/**
 * Dataset load, validation and indexing.
 *
 * The twin re-checks the cheap invariants the generator asserted so a
 * bad bundle fails loudly at startup instead of silently replaying inconsistent
 * data. Everything the fold assumes is established here: known event types, resolvable
 * locations, sorted timestamps, non-negative inventory.
 */

import { indexHandoffs } from './carton-transfer'
import { HANDLED_EVENT_TYPES } from '../flows'
import { componentRegistry, type FacilityComponents } from '../contracts/component-registry'
import { assertLayoutMatches, DatasetValidationError, validateDatasetContract } from '../contracts/validate-dataset'
import { createReduceContext, cloneWorldState, fold, initialWorldState } from './reduce'
import type {
  Dataset,
  DatasetSource,
  HandlingTask,
  TwinEvent,
  WorldState,
} from '../contracts/replay'

/** Snapshot cadence in sim ms. Three sim-minutes. */
export const SNAPSHOT_INTERVAL_MS = 3 * 60 * 1000

export { assertLayoutMatches, checkTimeline, DatasetValidationError, LayoutMismatchError, layoutContentHash } from '../contracts/validate-dataset'

export function validateDataset(dataset: Dataset, limit = 25): string[] {
  return validateDatasetContract(dataset, limit, HANDLED_EVENT_TYPES)
}

export { stockProblems as assertConservation } from '../contracts/stock'

export interface Snapshot {
  ts: number
  /** Index of the first event AFTER this snapshot's state. */
  cursor: number
  state: WorldState
}

export interface LoadedDataset extends Dataset {
  components: FacilityComponents
  snapshots: Snapshot[]
  ctx: ReturnType<typeof createReduceContext>
  /** Handling ledger indexed by the ids the inspector looks up. */
  handoffs: ReturnType<typeof indexHandoffs>
  handlingByTask: Map<string, HandlingTask>
  handlingByOperator: Map<string, HandlingTask[]>
  /** Wave release timestamps, for the scrubber's wave markers. */
  waveMarkers: { id: string; ts: number }[]
  pickMarkers: { location: string; ts: number; stockKey?: string; sku?: string }[]
}

/** Binary search: index of the last event with ts <= t, or -1. */
export function lastEventIndexAtOrBefore(events: readonly { ts: number }[], t: number): number {
  let lo = 0
  let hi = events.length - 1
  let result = -1
  while (lo <= hi) {
    const mid = (lo + hi) >> 1
    if (events[mid].ts <= t) {
      result = mid
      lo = mid + 1
    } else {
      hi = mid - 1
    }
  }
  return result
}

/** Precompute keyframe snapshots by folding forward from the start. */
export function buildSnapshots(
  dataset: Dataset,
  ctx: ReturnType<typeof createReduceContext>,
  intervalMs = adaptiveSnapshotInterval(dataset),
): Snapshot[] {
  const { events, meta } = dataset
  const snapshots: Snapshot[] = []

  let state = initialWorldState(dataset.master, meta.windowStart)
  let cursor = 0
  snapshots.push({ ts: meta.windowStart, cursor: 0, state: cloneWorldState(state) })

  for (let mark = meta.windowStart + intervalMs; mark <= meta.windowEnd; mark += intervalMs) {
    const pending: TwinEvent[] = []
    while (cursor < events.length && events[cursor].ts <= mark) {
      pending.push(events[cursor])
      cursor += 1
    }
    state = fold(state, pending, ctx, mark)
    snapshots.push({ ts: mark, cursor, state: cloneWorldState(state) })
  }

  return snapshots
}

/** Keep full-state checkpoint memory bounded as imported days and state maps grow. */
export function adaptiveSnapshotInterval(dataset: Dataset, componentCount = 0): number {
  const duration = Math.max(1, dataset.meta.windowEnd - dataset.meta.windowStart)
  const requested = dataset.meta.runtime?.snapshotTarget
  const stateSize =
    Object.keys(dataset.master.inventory).length +
    Object.keys(dataset.master.resources).length +
    Object.keys(dataset.master.orders).length + componentCount +
    Object.values(dataset.master.shuttleStorage ?? {}).reduce((count, storage) => count + storage.totes.length, 0)
  const memoryTarget = Math.max(12, Math.floor(2_000_000 / Math.max(1, stateSize)))
  const target = Math.max(12, Math.min(256, memoryTarget, requested ?? 256))
  return Math.max(SNAPSHOT_INTERVAL_MS, Math.ceil(duration / target))
}

/** Index of the last snapshot at or before `t`. */
export function snapshotIndexAt(snapshots: readonly Snapshot[], t: number): number {
  let lo = 0
  let hi = snapshots.length - 1
  let result = 0
  while (lo <= hi) {
    const mid = (lo + hi) >> 1
    if (snapshots[mid].ts <= t) {
      result = mid
      lo = mid + 1
    } else {
      hi = mid - 1
    }
  }
  return result
}

export interface LoadOptions {
  /** @deprecated Stock validation always runs, including for older callers. */
  checkConservation?: boolean
  snapshotIntervalMs?: number
}

/**
 * Load a dataset through the `DatasetSource` port, validate it, and index it.
 * Throws `DatasetValidationError` if the bundle is inconsistent — the app surfaces
 * that as a visible error rather than replaying nonsense.
 */
export async function loadDataset(
  source: DatasetSource,
  options: LoadOptions = {},
): Promise<LoadedDataset> {
  const [meta, master, sourceEvents, handling] = await Promise.all([
    source.meta(),
    source.master(),
    source.events(),
    source.handling(),
  ])

  const dataset: Dataset = { meta, master, events: sourceEvents, handling }

  // Geometry first: if the layout disagrees, every position in the bundle is suspect and
  // the per-event problems below would just be noise.
  assertLayoutMatches(meta)

  // Physics second: the speeds and mast geometry the generator timed the day with are
  // data in the bundle, not constants mirrored in the app. A bundle without them predates
  // the carried-physics contract and is refused like any other contract break.
  if (!meta.params?.speeds || !meta.params?.mast) {
    throw new DatasetValidationError(['meta.params incomplete — regenerate the bundle'])
  }

  let components: FacilityComponents
  try {
    components = componentRegistry.read(meta.layout?.components, master.locations ?? {})
  } catch (error) {
    throw new DatasetValidationError([error instanceof Error ? error.message : String(error)])
  }
  const problems = validateDatasetContract(dataset, 25, HANDLED_EVENT_TYPES, components)
  if (problems.length) throw new DatasetValidationError(problems)

  const events = components.size ? sourceEvents.map(event => componentRegistry.withMotion(event, components)) : sourceEvents
  dataset.events = events
  const ctx = createReduceContext(master, events)
  const interval = options.snapshotIntervalMs ?? adaptiveSnapshotInterval(dataset, components.size)
  const snapshots = buildSnapshots(dataset, ctx, interval)

  const handlingByTask = new Map<string, HandlingTask>()
  const handlingByOperator = new Map<string, HandlingTask[]>()
  for (const task of handling) {
    handlingByTask.set(task.id, task)
    const list = handlingByOperator.get(task.operatorId)
    if (list) list.push(task)
    else handlingByOperator.set(task.operatorId, [task])
  }

  const waveMarkers = events
    .filter((e) => e.type === 'WAVE_RELEASE' && e.refs.waveId)
    .map((e) => ({ id: e.refs.waveId as string, ts: e.ts }))

  const pickMarkers = events.flatMap(event => event.type === 'PICK_CONFIRM' && event.fromLoc && (event.payload?.qty ?? 0) > 0
    ? [{ location: event.fromLoc, ts: event.ts, sku: event.refs.sku,
        stockKey: event.refs.sku && !event.payload?.inventoryFrom ? event.fromLoc + '|' + event.refs.sku : undefined }]
    : [])

  return {
    ...dataset,
    components,
    snapshots,
    ctx,
    handoffs: indexHandoffs(dataset),
    handlingByTask,
    handlingByOperator,
    waveMarkers,
    pickMarkers,
  }
}
