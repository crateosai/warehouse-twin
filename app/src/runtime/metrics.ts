/**
 * Day metrics as cumulative series, folded once per dataset.
 *
 * A comparison needs more than two end-of-day totals. "B shipped 35 fewer orders" invites
 * the question the twin exists to answer — *when did that happen, and why* — so every
 * metric here is a series sampled across the window, not a scalar.
 *
 * This module folds *one* run; relating two of them lives in the comparison layer
 * (`layers/compare/compare-lib.ts`), which reads these series at the playhead and reports
 * where they came apart. The split is the core's rule: one run here, many runs in a layer.
 *
 * Folded from the event log rather than baked by the generator, so this works on any
 * bundle an adapter produces, including one with no generator behind it at all.
 */

import { completesPickLine, type Dataset, type TwinEvent } from '../contracts/replay'

/** How finely the series are sampled. One minute is well under any interesting feature. */
export const METRIC_STEP_MS = 60_000

export interface MetricSpec {
  id: string
  label: string
  /** Unit shown after the value. Empty for counts. */
  unit: string
  /**
   * Which direction is good. A comparison needs this to say whether a delta is an
   * improvement, and it is a property of the metric rather than of the reader — fewer
   * metres walked is always better, more orders shipped is always better.
   */
  better: 'higher' | 'lower'
  /** Cumulative series are read at the playhead; rate series are read as an average. */
  cumulative: boolean
}

export const METRICS: MetricSpec[] = [
  { id: 'ordersShipped', label: 'Orders shipped', unit: '', better: 'higher', cumulative: true },
  { id: 'linesPicked', label: 'Lines picked', unit: '', better: 'higher', cumulative: true },
  { id: 'travelKm', label: 'Distance travelled', unit: 'km', better: 'lower', cumulative: true },
  { id: 'labourHours', label: 'Labour on task', unit: 'h', better: 'lower', cumulative: true },
  { id: 'queueHours', label: 'Waiting at a face', unit: 'h', better: 'lower', cumulative: true },
  // Kept apart from queueing on purpose. A picker held up by another worker and a picker
  // held up by an empty face look identical on the floor and have nothing in common as
  // problems: the first is congestion, the second is a replenishment that did not land in
  // time. Folded into one number, the second hid completely behind the first.
  { id: 'starveHours', label: 'Waiting for stock', unit: 'h', better: 'lower', cumulative: true },
  { id: 'cartonsWaiting', label: 'Cartons at pack', unit: '', better: 'lower', cumulative: false },
  { id: 'stagedUnits', label: 'Freight in staging', unit: '', better: 'lower', cumulative: false },
]

export interface DayMetrics {
  /** Sample times, shared by every series. */
  times: number[]
  series: Record<string, number[]>
  /** End-of-day value for cumulative metrics; peak for level metrics. */
  totals: Record<string, number>
  /** Scenario name, for labelling. Falls back to the routing strategy. */
  name: string
}

function pathLength(path: number[][] | undefined): number {
  if (!path || path.length < 2) return 0
  let total = 0
  for (let i = 1; i < path.length; i += 1) {
    const [ax, , az] = path[i - 1]
    const [bx, , bz] = path[i]
    total += Math.hypot(bx - ax, bz - az)
  }
  return total
}

/**
 * Whether this event is a person or machine moving, rather than freight being carried.
 *
 * A person on foot says so with `equipment: null`, but the generator writes no nulls, so its
 * walkers never reach this fold. The people who work among robots name their role
 * instead: on a robot day they do the each-pick work that order pickers drive on a
 * conventional day, and leaving them out booked a robot zone as a third less labour.
 */
function isSelfPropelled(event: TwinEvent): boolean {
  return (
    typeof event.payload?.equipment === 'string' ||
    event.payload?.equipment === null ||
    typeof event.payload?.role === 'string'
  )
}

/**
 * Fold one dataset into its day metrics.
 *
 * Level metrics (things *waiting*) are accumulated as +1/-1 at their start and end, so a
 * queue depth is exact at every sample rather than approximated from arrival rates.
 */
export function dayMetrics(ds: Dataset): DayMetrics {
  const { windowStart, windowEnd } = ds.meta
  const steps = Math.max(1, Math.ceil((windowEnd - windowStart) / METRIC_STEP_MS) + 1)
  const times: number[] = []
  for (let i = 0; i < steps; i += 1) times.push(Math.min(windowEnd, windowStart + i * METRIC_STEP_MS))

  const bucketOf = (t: number) =>
    Math.min(steps - 1, Math.max(0, Math.ceil((t - windowStart) / METRIC_STEP_MS)))

  const zeros = () => new Array(steps).fill(0)
  const increments: Record<string, number[]> = {
    ordersShipped: zeros(),
    linesPicked: zeros(),
    travelKm: zeros(),
    labourHours: zeros(),
    queueHours: zeros(),
    starveHours: zeros(),
    cartonsWaiting: zeros(),
    stagedUnits: zeros(),
  }

  const shipped = new Set<string>()

  for (const event of ds.events) {
    // Count each event at the first sample that is at or after its timestamp.
    if (event.ts > windowEnd) continue
    const at = bucketOf(event.ts)

    if (event.type === 'PICK_CONFIRM') {
      if (completesPickLine(event)) increments.linesPicked[at] += 1
      // Reported cumulatively per tour, so the increment is this stop's share alone.
      // Concentrating stock trades travel for exactly this, and a comparison that
      // measured only distance would report the saving and hide the cost.
      increments.queueHours[at] += (event.payload?.queueMs ?? 0) / 3_600_000
      increments.starveHours[at] += (event.payload?.waitMs ?? 0) / 3_600_000
    }

    // An order is shipped once, at the first confirm that names it.
    if (event.type === 'SHIP_CONFIRM' && event.refs.orderId && !shipped.has(event.refs.orderId)) {
      shipped.add(event.refs.orderId)
      increments.ordersShipped[at] += 1
    }

    // A robot drives itself but is not labour, and its kilometres are not anyone's
    // walking: counted here, a robot day's saving in travel would be hidden by the robots
    // that made it. The traffic overlay still draws robots, since they occupy the floor.
    if (event.durMs && isSelfPropelled(event) && event.payload?.equipment !== 'AMR') {
      increments.travelKm[at] += pathLength(event.payload?.path as number[][]) / 1000
      increments.labourHours[at] += event.durMs / 3_600_000
    }

    // Level metrics: a carton joins the pack floor when it is built and leaves when a
    // pallet consumes it; a staged unit lands in a lane and leaves when it is loaded.
    if (event.type === 'CARTONIZE') increments.cartonsWaiting[at] += 1
    const consumed = event.payload?.consumed
    if (event.type === 'PALLETIZE' && Array.isArray(consumed)) {
      increments.cartonsWaiting[at] -= (consumed as string[]).length
      increments.stagedUnits[at] += 1
    }
    if (event.type === 'LOAD_SCAN' && event.payload?.kind) increments.stagedUnits[at] -= 1
  }

  const series: Record<string, number[]> = {}
  const totals: Record<string, number> = {}
  for (const spec of METRICS) {
    const running = increments[spec.id]
    const out = new Array(steps).fill(0)
    let sum = 0
    let peak = 0
    for (let i = 0; i < steps; i += 1) {
      sum += running[i]
      // Level metrics can be driven negative by an event pair the fold cannot see both
      // halves of (freight staged before the window, say). Clamping is honest here — a
      // queue cannot hold fewer than nothing — and the clamp is visible in the series.
      out[i] = spec.cumulative ? sum : Math.max(0, sum)
      peak = Math.max(peak, out[i])
    }
    series[spec.id] = out
    totals[spec.id] = spec.cumulative ? out[steps - 1] : peak
  }

  return {
    times,
    series,
    totals,
    name: ds.meta.scenario?.name ?? ds.meta.routingStrategy ?? 'run',
  }
}

/** Value of a series at a wall-clock instant. */
export function valueAt(metrics: DayMetrics, id: string, t: number): number {
  const series = metrics.series[id]
  if (!series?.length) return 0
  if (t >= metrics.times[metrics.times.length - 1]) return series[series.length - 1]
  const i = Math.min(
    series.length - 1,
    Math.max(0, Math.floor((t - metrics.times[0]) / METRIC_STEP_MS)),
  )
  return series[i]
}
