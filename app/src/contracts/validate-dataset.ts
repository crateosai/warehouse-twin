import { transportProblems } from './transport.ts'
import { asnProblems } from './asns.ts'
import { inventoryDetailProblems, stockProblems } from './stock.ts'
import { dimensionReview } from './dimensions.ts'
import { orderLineIds, unknownEventReferences } from './event-references.ts'
import { componentRegistry, type FacilityComponents } from './component-registry.ts'
import { readModelPlacements } from './asset-library.ts'
import { SITE_ASPECTS, groundingProblems } from './provenance.ts'
import { shuttleOpeningProblem } from './shuttle-storage.ts'
import { EVENT_TYPES, type Dataset, type EventType, type TwinEvent } from './replay.ts'

const contractEventTypes = new Set(EVENT_TYPES)

export class DatasetValidationError extends Error {
  readonly problems: string[]

  constructor(problems: string[]) {
    super(`Dataset failed validation:\n${problems.map((p) => `  • ${p}`).join('\n')}`)
    this.name = 'DatasetValidationError'
    this.problems = problems
  }
}

/**
 * Validate the bundle. Collects up to `limit` problems rather than throwing on the
 * first, so a broken generator run reports its whole failure surface at once.
 */
export class LayoutMismatchError extends Error {
  constructor(expected: string, actual: string) {
    super(
      `Dataset layout does not match its own hash (bundle says ${actual}, layout hashes to ${expected}). ` +
        'meta.layout was changed after the bundle was written — regenerate it.',
    )
    this.name = 'LayoutMismatchError'
  }
}

function canonicalJson(value: unknown): string {
  if (Array.isArray(value)) return `[${value.map(canonicalJson).join(',')}]`
  if (value && typeof value === 'object') {
    const entries = Object.entries(value as Record<string, unknown>).sort(([a], [b]) =>
      a < b ? -1 : a > b ? 1 : 0,
    )
    return `{${entries.map(([key, item]) => `${JSON.stringify(key)}:${canonicalJson(item)}`).join(',')}}`
  }
  return JSON.stringify(value)
}

/** FNV-1a over canonical JSON — the generator's `content_hash`, byte for byte. */
export function layoutContentHash(layout: unknown): string {
  const bytes = new TextEncoder().encode(canonicalJson(layout))
  let digest = 0x811c9dc5
  for (const byte of bytes) {
    digest ^= byte
    digest = Math.imul(digest, 0x01000193) >>> 0
  }
  return `content-v1:${digest.toString(16).padStart(8, '0')}`
}

/**
 * The layout is the building the scene draws, and every position in the bundle was
 * computed against it. Its hash is a digest of the layout itself, written by whoever wrote
 * the bundle — the generator or an adapter — so a layout edited afterwards, or a bundle
 * written without one, is refused rather than drawn under actors it no longer matches.
 */
export function assertLayoutMatches(meta: Dataset['meta']): void {
  const expected = meta.layout ? layoutContentHash(meta.layout) : 'content-v1:<layout-content>'
  if (!meta.layout || meta.layoutHash !== expected) {
    throw new LayoutMismatchError(expected, meta.layoutHash)
  }
}

export function validateDatasetContract(
  dataset: Dataset, limit = 25, handledTypes: ReadonlySet<EventType> = contractEventTypes,
  configuredComponents?: FacilityComponents,
): string[] {
  const problems: string[] = []
  const { meta, master, events } = dataset
  const push = (msg: string) => {
    if (problems.length < limit) problems.push(msg)
  }

  if (!master.facility) push('master.facility is missing')
  if (!master.locations || Object.keys(master.locations).length === 0) {
    push('master.locations is empty')
  }
  let components: FacilityComponents = new Map()
  try {
    components = configuredComponents ?? componentRegistry.read(meta.layout?.components, master.locations ?? {})
    readModelPlacements(meta.layout?.models)
    dimensionReview(meta.layout)
  } catch (error) {
    push(error instanceof Error ? error.message : String(error))
  }
  const openingProblem = shuttleOpeningProblem(master, components, events)
  if (openingProblem) push(openingProblem)

  // Referential integrity + ordering, in one pass over the log.
  let previous: TwinEvent | undefined
  const seenIds = new Set<string>()
  const orderLines = orderLineIds(master.orders)

  for (let i = 0; i < events.length; i += 1) {
    const e = events[i]

    if (!handledTypes.has(e.type)) {
      push(`event ${e.id}: no flow owns event type "${e.type}"`)
    }
    if (!Number.isFinite(e.ts)) {
      push(`event ${e.id}: ts is not a finite number`)
    }
    if (seenIds.has(e.id)) {
      push(`duplicate event id "${e.id}"`)
    }
    seenIds.add(e.id)

    if (previous) {
      if (e.ts < previous.ts) {
        push(`events out of order at index ${i}: ${previous.id} (${previous.ts}) then ${e.id} (${e.ts})`)
      } else if (e.ts === previous.ts && e.id < previous.id) {
        push(`tie at ts ${e.ts} not broken by id: ${previous.id} then ${e.id}`)
      }
    }
    previous = e

    if (e.fromLoc && !master.locations[e.fromLoc]) {
      push(`event ${e.id}: unknown fromLoc "${e.fromLoc}"`)
    }
    if (e.toLoc && !master.locations[e.toLoc]) {
      push(`event ${e.id}: unknown toLoc "${e.toLoc}"`)
    }
    const inventoryFrom = e.payload?.inventoryFrom
    if (inventoryFrom !== undefined && (e.type !== 'PICK_CONFIRM' || typeof inventoryFrom !== 'string' ||
      !Object.prototype.hasOwnProperty.call(master.locations, inventoryFrom))) {
      push(`event ${e.id}: invalid pick inventory location ${String(inventoryFrom)}`)
    }
    if (e.payload?.part !== undefined && (e.type !== 'PICK_CONFIRM' || typeof e.payload.part !== 'boolean')) {
      push(`event ${e.id}: part requires a boolean on a pick confirmation`)
    }
    if (e.type === 'CART_SETUP' || e.type === 'CART_DROPOFF') {
      const station = e.toLoc ?? e.fromLoc
      if (typeof e.actorId !== 'string' || !e.actorId.trim() || !station ||
        !Object.prototype.hasOwnProperty.call(master.locations, station) ||
        (e.fromLoc && e.toLoc && e.fromLoc !== e.toLoc) ||
        (e.payload?.station !== undefined && e.payload.station !== station) ||
        (e.payload?.cart !== undefined && e.payload.cart !== e.actorId)) {
        push(`event ${e.id}: cart work requires a worker at one known station`)
      }
      if (e.type === 'CART_SETUP' && (typeof e.refs.lpn !== 'string' || !e.refs.lpn.trim() || e.refs.lpn === e.actorId ||
        (e.payload?.cartonId !== undefined && e.payload.cartonId !== e.refs.lpn))) {
        push(`event ${e.id}: cart setup requires a carton distinct from its worker`)
      }
      const slot = e.payload?.slot
      if (e.type === 'CART_SETUP' && slot !== undefined &&
         (typeof slot !== 'number' || !Number.isSafeInteger(slot) || slot < 0)) {
        push(`event ${e.id}: cart slot must be a nonnegative integer`)
      }
    }
    for (const reference of unknownEventReferences(e.refs, master, orderLines)) push(`event ${e.id}: ${reference}`)
    const componentProblem = componentRegistry.eventProblem(e, components)
    if (componentProblem) push(`event ${e.id}: ${componentProblem}`)
    if (e.durMs !== undefined && (!Number.isFinite(e.durMs) || e.durMs < 0)) {
      push(`event ${e.id}: durMs must be a non-negative number`)
    }
    const timelineProblem = checkTimeline(e.payload?.timeline, e.payload?.path, e.durMs)
    if (timelineProblem) push(`event ${e.id}: ${timelineProblem}`)
  }

  if (problems.length === 0) {
    for (const problem of componentRegistry.bundleProblems(master, events, components)) push(problem)
  }

  const byEventId = new Map(events.map((event) => [event.id, event]))
  for (const task of dataset.handling) {
    if (task.travelMs + task.handleMs > task.endTs - task.assignedTs) {
      push(`handling ${task.id}: travelMs + handleMs exceeds elapsed time`)
    }
    for (const id of task.eventIds) {
      const event = byEventId.get(id)
      if (!event) {
        push(`handling ${task.id}: unknown eventId "${id}"`)
      } else if (event.ts < task.assignedTs || event.ts + (event.durMs ?? 0) > task.endTs) {
        push(`handling ${task.id}: event ${id} falls outside its task window`)
      }
    }
  }

  // Opening balances must reference real locations and SKUs, and start
  // non-negative — otherwise the conservation check below is measuring nothing.
  if (!master.inventory) {
    push('master.inventory is missing. Provide opening balances keyed by location ID and SKU as LOCATION|SKU.')
  } else {
    for (const key in master.inventory) {
      const qty = master.inventory[key]
      const sep = key.indexOf('|')
      if (sep < 0) {
        push(`master.inventory key "${key}" is not "locId|sku"`)
        continue
      }
      const locId = key.slice(0, sep)
      const sku = key.slice(sep + 1)
      if (!master.locations[locId]) push(`master.inventory "${key}": unknown location "${locId}"`)
      if (!master.skus[sku]) push(`master.inventory "${key}": unknown sku "${sku}"`)
      if (!Number.isFinite(qty) || qty < 0) {
        push(`master.inventory "${key}": opening qty must be a non-negative number`)
      }
    }
  }
  // Optional detail and inbound records. Carried for later use; checked only for contradictions.
  if (master.inventory) for (const problem of inventoryDetailProblems(master)) push(problem)
  for (const problem of asnProblems(master)) push(problem)
  for (const problem of transportProblems(master)) push(problem)

  if (!problems.length) problems.push(...stockProblems(dataset))

  // Provenance, when the bundle states it. A generated day may not claim an observed
  // anything; an imported one must use the four words and nothing else.
  if (meta.grounding !== undefined) {
    for (const problem of groundingProblems(meta.grounding, SITE_ASPECTS, meta.source?.kind ?? 'synthetic')) push(problem)
  }

  return problems
}

/**
 * A motion timeline has to be one the path can be walked by: a whole number of milliseconds
 * per vertex, starting at 0, never going back, ending at `durMs`. Anything else would put
 * the actor somewhere the event does not say, or leave it there after the event has ended.
 */
export function checkTimeline(timeline: unknown, path: unknown, durMs: number | undefined): string | undefined {
  if (timeline === undefined) return undefined
  if (!Array.isArray(timeline) || !Array.isArray(path)) return 'timeline needs a path'
  if (timeline.length !== path.length) return `timeline has ${timeline.length} entries for ${path.length} path vertices`
  if (timeline.some((v) => !Number.isInteger(v))) return 'timeline entries must be whole milliseconds'
  if (timeline[0] !== 0) return 'timeline must start at 0'
  for (let i = 1; i < timeline.length; i += 1) {
    if (timeline[i] < timeline[i - 1]) return `timeline goes back at vertex ${i}`
  }
  if (timeline[timeline.length - 1] !== durMs) return `timeline ends at ${timeline[timeline.length - 1]}, not durMs ${durMs}`
  return undefined
}
