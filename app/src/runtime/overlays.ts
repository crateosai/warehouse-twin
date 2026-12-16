/**
 * Analysis overlays — the same day, asked different questions.
 *
 * Each overlay is a fold over the event log into something the scene can colour. They are
 * modes rather than toggles because they answer *different* questions about one floor and
 * are best read one at a time: pick density says where the work is, traffic says where the
 * driving is, and the interesting finding is usually where those two disagree.
 *
 * Traffic in particular costs nothing to compute. Every motion event already carries its
 * baked path polyline — the renderer interpolates along it — so floor traffic is a
 * rasterisation of data the bundle already ships, with no simulation and no generator
 * change. That it was sitting there unused is the reason to build this first.
 */

import type { Dataset, FindingKind, TwinEvent } from '../contracts/replay'

export type OverlayMode = 'none' | 'density' | 'traffic' | 'congestion'

export const OVERLAYS: { id: OverlayMode; label: string; hint: string }[] = [
  { id: 'none', label: 'None', hint: 'the building as it runs' },
  { id: 'density', label: 'Pick density', hint: 'where the work is' },
  { id: 'traffic', label: 'Traffic', hint: 'where the driving is' },
  { id: 'congestion', label: 'Congestion', hint: 'pick queue time or explicitly modeled overlap' },
]

/** Metres per traffic cell. Fine enough to resolve an aisle, coarse enough to stay cheap. */
export const TRAFFIC_CELL_M = 2

/**
 * Time resolution of the accumulation — 144 slices over a twelve-hour day is five minutes.
 *
 * Was 24, which is half-hourly, and the interpolation between slices then smeared every
 * pass across thirty minutes: a truck crossing a cell in ten seconds painted that cell
 * growing steadily for half an hour, so heat appeared and climbed in places with no
 * vehicle anywhere near them. The blend is what makes growth continuous rather than
 * stepped, so the answer is finer slices rather than no blending.
 *
 * 144 prefix grids at 9,000 cells is about 5 MB, held once per dataset.
 */
export const TRAFFIC_SLICES = 144

/**
 * Traffic and congestion answer an operational "where is it happening now?" question.
 * Keeping one hour of evidence avoids turning a busy day into an eventually solid map,
 * while remaining wide enough that reconstructed event timing does not flicker.
 */
export const OPERATING_WINDOW_MS = 60 * 60_000

export interface TrafficGrid {
  /** Cells across x and z. */
  cols: number
  rows: number
  cellSize: number
  /** Grid origin in world metres. */
  origin: [number, number]
  /** Metres travelled through each cell by the end of the day, row-major. */
  metres: Float32Array
  /** The busiest rolling-window cell over the whole day, for normalising colour. */
  peak: number
  /** Per-cell maximum seen in any rolling operating window. */
  reference: Float32Array
  /**
   * Metres accumulated up to the end of each time slice, so the overlay can show the day
   * building rather than only its total.
   *
   * Prefix sums rather than per-slice deltas: reading is then O(1) at any playhead
   * position and costs nothing to scrub backwards, which matters because the alternative
   * is re-summing 24 grids every time someone drags the scrubber.
   */
  prefix: Float32Array[]
  sliceMs: number
  startMs: number
  rollingWindowMs: number
  /** A zero field, for reading before anything has happened. Allocated on first use. */
  empty?: Float32Array
}

/**
 * The rolling operating window as it stood at an instant, interpolated between slices.
 *
 * The slices are half-hourly, and reading the containing one directly made the surface
 * jump twenty-four times across a day — at 240x that is a stutter, not growth. Blending
 * between the bracketing prefixes turns the same data into continuous accumulation, which
 * is what it actually is: the prefix sums are exact at slice boundaries and the values
 * between them rise monotonically, so interpolation cannot invent traffic that never
 * happened.
 *
 * Returns the whole-day grid when `t` is undefined, which is what an audit of total route
 * distance wants. The interactive view subtracts the cumulative field one hour earlier,
 * so old traffic ages out instead of eventually saturating the entire building.
 */
export function trafficAt(grid: TrafficGrid, t?: number, out?: Float32Array): Float32Array {
  if (t === undefined) return grid.metres
  const zero = (grid.empty ??= new Float32Array(grid.metres.length))
  const last = grid.prefix.length - 1
  const cumulative = (at: number) => {
    const position = (at - grid.startMs) / grid.sliceMs
    if (position <= 0) return { from: zero, to: zero, blend: 0 }
    if (position >= last + 1) {
      return { from: grid.prefix[last], to: grid.prefix[last], blend: 0 }
    }
    const index = Math.max(0, Math.floor(position))
    const blend = Math.max(0, Math.min(1, position - index))
    return {
      from: index === 0 ? zero : grid.prefix[Math.min(index - 1, last)],
      to: grid.prefix[Math.min(index, last)],
      blend,
    }
  }

  // Past the end of the day the picture holds at the last window, not at an empty one:
  // clamping each end separately read zero traffic there, which only looked right while
  // the day's last window happened to be quiet.
  const at = Math.min(t, grid.startMs + (last + 1) * grid.sliceMs)
  const end = cumulative(at)
  const start = cumulative(at - grid.rollingWindowMs)
  const target = out && out.length === zero.length ? out : new Float32Array(zero.length)
  for (let i = 0; i < target.length; i += 1) {
    const endValue = end.from[i] + (end.to[i] - end.from[i]) * end.blend
    const startValue = start.from[i] + (start.to[i] - start.from[i]) * start.blend
    target[i] = Math.max(0, endValue - startValue)
  }
  return target
}

function isTrafficEvent(ds: Dataset, event: TwinEvent): boolean {
  // Synthetic runs distinguish powered travel in the event payload. Imported runs carry
  // reconstructed operator routes without inventing equipment assignments; those routes
  // are still the intended input to the explicitly modeled-schematic traffic layer.
  return ds.meta.layout?.mode === 'inferred' || typeof event.payload?.equipment === 'string'
}

/**
 * Metres driven through every cell of the floor.
 *
 * Walks each baked polyline and accumulates segment length into the cells it crosses,
 * sampling along the segment rather than only at its endpoints — a 40 m corridor run would
 * otherwise deposit its whole length in two cells and leave the corridor between them
 * reading as empty, which is precisely backwards.
 */
/**
 * How far off a corridor's centreline a point is still considered to be *on* it.
 *
 * Machines keep right, so every corridor carries two lanes about 1.7 m apart and the raw
 * paths paint each one as its own stripe. That is true of the traffic and useless as a
 * map: the question is how much a corridor carries, not which side of it a particular
 * truck was on, and two thin parallel ridges read as two corridors rather than one busy
 * one. Slightly wider than the lane offset itself so a keeping-right path snaps but a
 * genuine spur into a rack face does not.
 */
const LANE_SNAP_M = 1.2

/** The corridor centrelines, split by axis, for snapping paths onto. */
function centrelines(ds: Dataset) {
  const graph = ds.meta.layout?.graph
  const alongX: { fixed: number; lo: number; hi: number }[] = []
  const alongZ: { fixed: number; lo: number; hi: number }[] = []
  for (const segment of graph ?? []) {
    ;(segment.axis === 'x' ? alongX : alongZ).push(segment)
  }
  return { alongX, alongZ }
}

export function overlaySpan(ds: Dataset): { x0: number; x1: number; z0: number; z1: number } {
  const size = ds.meta.layout?.buildingSize
  if (ds.meta.layout?.mode && Array.isArray(size) && size.length === 3) {
    const width = Number(size[0])
    const depth = Number(size[2])
    if (Number.isFinite(width) && width > 0 && Number.isFinite(depth) && depth > 0) {
      return { x0: 0, x1: width, z0: 0, z1: depth }
    }
  }
  // A generated building: the floor plus its yard, whatever size the profile made it.
  const width = Array.isArray(size) ? Number(size[0]) : 180
  const depth = Array.isArray(size) ? Number(size[2]) : 90
  return { x0: -10, x1: width + 10, z0: -80, z1: depth + 10 }
}

export function trafficGrid(ds: Dataset, span = overlaySpan(ds)): TrafficGrid {
  const cellSize = TRAFFIC_CELL_M
  const cols = Math.ceil((span.x1 - span.x0) / cellSize)
  const rows = Math.ceil((span.z1 - span.z0) / cellSize)
  const startMs = ds.meta.windowStart
  const sliceMs = Math.max(1, Math.ceil((ds.meta.windowEnd - startMs) / TRAFFIC_SLICES))
  const slices = Array.from({ length: TRAFFIC_SLICES }, () => new Float32Array(cols * rows))

  const { alongX, alongZ } = centrelines(ds)

  /** Pull a point onto the corridor it is travelling, if it is beside one. */
  const snap = (x: number, z: number): [number, number] => {
    // An x-axis corridor runs east-west at a fixed z, so it corrects the point's z.
    for (const segment of alongX) {
      if (x < segment.lo || x > segment.hi) continue
      if (Math.abs(z - segment.fixed) <= LANE_SNAP_M) return [x, segment.fixed]
    }
    for (const segment of alongZ) {
      if (z < segment.lo || z > segment.hi) continue
      if (Math.abs(x - segment.fixed) <= LANE_SNAP_M) return [segment.fixed, z]
    }
    return [x, z]
  }

  const deposit = (rawX: number, rawZ: number, amount: number, at: number) => {
    const [x, z] = snap(rawX, rawZ)
    const cx = Math.floor((x - span.x0) / cellSize)
    const cz = Math.floor((z - span.z0) / cellSize)
    if (cx < 0 || cz < 0 || cx >= cols || cz >= rows) return
    const slice = Math.min(
      TRAFFIC_SLICES - 1,
      Math.max(0, Math.floor((at - startMs) / sliceMs)),
    )
    slices[slice][cz * cols + cx] += amount
  }

  for (const event of ds.events) {
    if (!isTrafficEvent(ds, event)) continue
    const path = event.payload?.path as number[][] | undefined
    if (!path || path.length < 2) continue

    for (let i = 1; i < path.length; i += 1) {
      const [ax, , az] = path[i - 1]
      const [bx, , bz] = path[i]
      const length = Math.hypot(bx - ax, bz - az)
      if (length <= 0) continue
      // One sample per half cell, so no cell a segment crosses is skipped.
      const steps = Math.max(1, Math.ceil(length / (cellSize / 2)))
      const share = length / steps
      for (let s = 0; s < steps; s += 1) {
        const u = (s + 0.5) / steps
        // Timed at the point along the move, not at the event's start: a two-minute run
        // across the building would otherwise deposit its far end in the slice it left.
        const at = event.ts + (event.durMs ?? 0) * ((i - 1 + u) / (path.length - 1))
        deposit(ax + (bx - ax) * u, az + (bz - az) * u, share, at)
      }
    }
  }

  const prefix: Float32Array[] = []
  const running = new Float32Array(cols * rows)
  for (const slice of slices) {
    for (let i = 0; i < running.length; i += 1) running[i] += slice[i]
    prefix.push(running.slice())
  }
  const metres = prefix[prefix.length - 1]
  const rollingWindowMs = OPERATING_WINDOW_MS
  const rollingSlices = Math.max(1, Math.ceil(rollingWindowMs / sliceMs))
  const reference = new Float32Array(cols * rows)
  for (let end = 0; end < prefix.length; end += 1) {
    const before = end - rollingSlices >= 0 ? prefix[end - rollingSlices] : undefined
    for (let i = 0; i < reference.length; i += 1) {
      const value = prefix[end][i] - (before?.[i] ?? 0)
      if (value > reference[i]) reference[i] = value
    }
  }

  let peak = 0
  for (const v of reference) if (v > peak) peak = v
  if (peak > 0 && peak < MEANINGFUL_PEAK.traffic) {
    const scale = MEANINGFUL_PEAK.traffic / peak
    for (let i = 0; i < reference.length; i += 1) reference[i] *= scale
    peak = MEANINGFUL_PEAK.traffic
  }
  return {
    cols,
    rows,
    cellSize,
    origin: [span.x0, span.z0],
    metres,
    peak,
    reference,
    prefix,
    sliceMs,
    startMs,
    rollingWindowMs,
  }
}

/**
 * Time spent queueing at each pick face.
 *
 * Shares the racking heatmap's shape so it can reuse it directly — same mesh, same
 * instance order, a different question. Density colours a face by how often it was
 * visited; congestion colours it by how long people stood waiting to.
 */
/**
 * Pick visits per face over the whole day.
 *
 * The engine folds pick density per frame, which is what the overlay draws — but a frame
 * cannot be its own scale. Without a whole-day reference the busiest face *so far* is
 * painted as the busiest face there will ever be, so the surface is at full height and
 * full red within minutes of the first wave and stays there.
 */
export function pickDensityByFace(ds: Dataset): Record<string, number> {
  const out: Record<string, number> = {}
  for (const event of ds.events) {
    if (event.type !== 'PICK_CONFIRM' || !event.fromLoc) continue
    out[event.fromLoc] = (out[event.fromLoc] ?? 0) + 1
  }
  return out
}

/**
 * Convert point-like WMS address counts into logical aisle load for an inferred layout.
 * The total count is preserved, but every address on a schematic aisle receives the same
 * share. This avoids implying surveyed hotspot precision that inferred coordinates do not
 * possess while retaining the useful question: which logical aisles carry the work?
 */
export function inferredAisleDensity(
  ds: Dataset,
  byLocation: Record<string, number>,
): Record<string, number> {
  if (ds.meta.layout?.mode !== 'inferred') return byLocation

  const members = new Map<string, string[]>()
  const totals = new Map<string, number>()
  for (const location of Object.values(ds.master.locations)) {
    if (location.type !== 'EACH_PICK' && location.type !== 'CASE_PICK') continue
    const key = `${location.zone}\u0000${location.aisle ?? 'unknown'}`
    const group = members.get(key) ?? []
    group.push(location.id)
    members.set(key, group)
    totals.set(key, (totals.get(key) ?? 0) + (byLocation[location.id] ?? 0))
  }

  const result: Record<string, number> = {}
  for (const [key, ids] of members) {
    const share = (totals.get(key) ?? 0) / ids.length
    if (share <= 0) continue
    for (const id of ids) result[id] = share
  }
  return result
}

type CongestionPoint = [at: number, locationId: string, milliseconds: number]
const CONGESTION_SERIES = new WeakMap<Dataset, CongestionPoint[]>()

function congestionSeries(ds: Dataset): CongestionPoint[] {
  const cached = CONGESTION_SERIES.get(ds)
  if (cached) return cached

  let timed = false
  const observed: CongestionPoint[] = []
  for (const event of ds.events) {
    if (event.type !== 'PICK_CONFIRM' || !event.fromLoc) continue
    const queued = event.payload?.queueMs
    if (queued === undefined || !Number.isFinite(queued) || queued < 0) continue
    timed = true
    if (queued > 0) observed.push([event.ts, event.fromLoc, queued])
  }
  const capability = ds.meta.presentation?.features.analysisOverlays?.congestion
  if (timed || !capability?.supported || capability.classification !== 'modeled-schematic') {
    CONGESTION_SERIES.set(ds, observed)
    return observed
  }

  // No queue measure was supplied. Model contention as service demand beyond one worker
  // in the same logical aisle during a ten-second interval. Completion times come from
  // source work; handle duration and aisle geometry may be inferred and are disclosed by
  // the presentation contract as modeled-schematic rather than observed congestion.
  const bucketMs = 10_000
  const demand = new Map<string, Map<string, number>>()
  const groupFor = (locationId: string) => {
    const location = ds.master.locations[locationId]
    return location ? `${location.zone}\u0000${location.aisle ?? 'unknown'}` : undefined
  }
  for (const task of ds.handling) {
    if (task.type !== 'PICK' || !task.fromLoc) continue
    const rawEnd = task.endTs
    const rawStart = task.endTs - Math.max(1, task.handleMs)
    if (rawEnd <= rawStart) continue
    const group = groupFor(task.fromLoc)
    if (!group) continue
    for (
      let bucket = Math.floor(rawStart / bucketMs);
      bucket <= Math.floor((rawEnd - 1) / bucketMs);
      bucket += 1
    ) {
      const overlap = Math.max(
        0,
        Math.min(rawEnd, (bucket + 1) * bucketMs) - Math.max(rawStart, bucket * bucketMs),
      )
      if (overlap <= 0) continue
      const key = `${group}\u0000${bucket}`
      const byFace = demand.get(key) ?? new Map<string, number>()
      byFace.set(task.fromLoc, (byFace.get(task.fromLoc) ?? 0) + overlap)
      demand.set(key, byFace)
    }
  }
  const modeled: CongestionPoint[] = []
  for (const [key, byFace] of demand) {
    let total = 0
    for (const value of byFace.values()) total += value
    const overflow = Math.max(0, total - bucketMs)
    if (overflow <= 0) continue
    const bucket = Number(key.slice(key.lastIndexOf('\u0000') + 1))
    for (const [locationId, value] of byFace) {
      modeled.push([(bucket + 1) * bucketMs, locationId, overflow * (value / total)])
    }
  }
  modeled.sort((left, right) => left[0] - right[0] || left[1].localeCompare(right[1]))
  CONGESTION_SERIES.set(ds, modeled)
  return modeled
}

export function congestionByFace(ds: Dataset, upto?: number, since?: number): Record<string, number> {
  const out: Record<string, number> = {}
  for (const [at, locationId, milliseconds] of congestionSeries(ds)) {
    if (upto !== undefined && at > upto) break
    if (since !== undefined && at <= since) continue
    out[locationId] = (out[locationId] ?? 0) + milliseconds
  }
  return out
}

/** Maximum congestion accumulated at each face in any rolling operating window. */
export function congestionReferenceByFace(
  ds: Dataset,
  windowMs = OPERATING_WINDOW_MS,
): Record<string, number> {
  const grouped = new Map<string, Array<[number, number]>>()
  for (const [at, locationId, milliseconds] of congestionSeries(ds)) {
    const points = grouped.get(locationId) ?? []
    points.push([at, milliseconds])
    grouped.set(locationId, points)
  }

  const out: Record<string, number> = {}
  for (const [locationId, points] of grouped) {
    let start = 0
    let total = 0
    let peak = 0
    for (let end = 0; end < points.length; end += 1) {
      total += points[end][1]
      while (points[start][0] <= points[end][0] - windowMs) {
        total -= points[start][1]
        start += 1
      }
      if (total > peak) peak = total
    }
    if (peak > 0) out[locationId] = peak
  }
  return out
}

/**
 * Which overlay explains which finding.
 *
 * The tour switches lens per finding, because a caption alone asserts a problem while the
 * matching overlay shows it. Congestion findings want the congestion heat; an aisle
 * carrying triple its share wants pick density, which is what makes the imbalance
 * visible rather than merely stated.
 */
export const OVERLAY_FOR_FINDING: Record<FindingKind, OverlayMode> = {
  'face-congestion': 'congestion',
  'aisle-imbalance': 'density',
  'pack-dwell': 'none',
  'staging-dwell': 'none',
  // Was missing entirely and fell through the caller's `?? 'none'` — the same answer by
  // accident, which is the kind of correctness that stops being correct without warning.
  'door-wait': 'none',
  'labour-wait': 'none',
  // Realism kinds. They cannot reach the tour, which is the only thing that switches a
  // lens, so these are unreachable rather than chosen. Keyed by FindingKind all the same:
  // exhaustiveness is the point, and a new kind arriving with no lens is precisely the
  // hole `Record<string, …>` left open.
  collision: 'none',
  turning: 'none',
  'idle-in-aisle': 'none',
  'in-furniture': 'none',
}



/** The grid every overlay is rendered on, so all three share one surface. */
export interface FieldSpec {
  cols: number
  rows: number
  cellSize: number
  origin: [number, number]
}

export function fieldSpec(grid: TrafficGrid): FieldSpec {
  return { cols: grid.cols, rows: grid.rows, cellSize: grid.cellSize, origin: grid.origin }
}

/**
 * Sparse per-location measures rasterised onto the shared grid.
 *
 * Pick density and congestion are values at points; traffic is already a field. Splatting
 * the points with a radial falloff rather than dropping each into one cell is what lets
 * them share a renderer — and it is also more honest: the congestion at a face is not
 * confined to a two-metre square, it is a queue standing in the aisle around it.
 */
export function splat(
  ds: Dataset,
  byLocation: Record<string, number>,
  spec: FieldSpec,
  // Tight: a queue at a face occupies the aisle beside it, not a six-metre circle. Wider
  // splats merged neighbouring faces into one broad mound and lost which face was actually
  // the problem — which is the only thing the overlay is for.
  radiusM = 1.8,
): Float32Array {
  const field = new Float32Array(spec.cols * spec.rows)
  const radius = Math.max(1, Math.round(radiusM / spec.cellSize))

  for (const [id, value] of Object.entries(byLocation)) {
    if (value <= 0) continue
    const loc = ds.master.locations[id]
    if (!loc) continue
    const cx = Math.floor((loc.pos[0] - spec.origin[0]) / spec.cellSize)
    const cz = Math.floor((loc.pos[2] - spec.origin[1]) / spec.cellSize)

    for (let dz = -radius; dz <= radius; dz += 1) {
      for (let dx = -radius; dx <= radius; dx += 1) {
        const x = cx + dx
        const z = cz + dz
        if (x < 0 || z < 0 || x >= spec.cols || z >= spec.rows) continue
        const distance = Math.hypot(dx, dz)
        if (distance > radius) continue
        // Falls off with the square of distance rather than linearly, so a splat is a
        // peak with skirts rather than a cone — the value stays concentrated where it was
        // measured instead of being spread evenly out to the radius.
        const falloff = 1 - distance / (radius + 1)
        field[z * spec.cols + x] += value * falloff * falloff
      }
    }
  }
  return field
}

/**
 * What counts as a *meaningful* worst case, per overlay, in the metric's own units.
 *
 * Scaling to the day's own maximum answers "where is the worst of it" but never "is any of
 * it bad". Congestion on this building peaks at two and a half minutes of cumulative
 * queueing at one face — negligible — and normalising to that painted it as a full-height
 * red spike, which reads as a serious problem where there is none.
 *
 * A floor fixes that without hiding anything: when the day's peak is below it the surface
 * stays low, and when a day genuinely is worse the peak takes over and the floor stops
 * mattering. The alternative is an overlay that looks identical on a calm day and a crisis.
 */
export const MEANINGFUL_PEAK = {
  /** Queued time at one face within an hour. Five minutes is operationally visible. */
  congestion: 5 * 60_000,
  /** Metres driven through one 2 m cell within an hour. */
  traffic: 400,
  /** Pick visits to one face over a day. */
  density: 40,
}

/**
 * Scale a per-location measure so the field is normalised against a meaningful worst case
 * rather than its own maximum.
 *
 * Splatting is linear, so scaling the inputs scales the field — which means the floor can
 * be expressed in the units someone actually reasons about (minutes of queueing, visits)
 * rather than in splatted grid values nobody can interpret.
 */
export function withFloor(
  byLocation: Record<string, number>,
  floor: number,
): Record<string, number> {
  let peak = 0
  for (const value of Object.values(byLocation)) if (value > peak) peak = value
  if (peak <= 0 || peak >= floor) return byLocation

  const boost = floor / peak
  const out: Record<string, number> = {}
  for (const [id, value] of Object.entries(byLocation)) out[id] = value * boost
  return out
}

/** The largest value in a field, for normalising height and colour. */
export function fieldPeak(field: Float32Array): number {
  let peak = 0
  for (const v of field) if (v > peak) peak = v
  return peak
}

/** Robust scale that prevents one extreme location from blacking out a large facility. */
export function robustReferencePeak(values: Float32Array, quantile = 0.99): number {
  const nonzero = Array.from(values).filter((value) => value > 0).sort((a, b) => a - b)
  if (!nonzero.length) return 0
  const index = Math.min(nonzero.length - 1, Math.max(0, Math.ceil(nonzero.length * quantile) - 1))
  return nonzero[index]
}
