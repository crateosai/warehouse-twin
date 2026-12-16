/**
 * Motion — path interpolation.
 *
 * Position between events is a closed-form function of ABSOLUTE `t`, never an
 * accumulation of frame deltas. That is what makes 240x playback and backward
 * scrubbing exact: there is no integration step to drift.
 *
 * Speed along a leg is uniform, deliberately. A task log — ours or a customer's — states
 * where someone went and between which two timestamps, and says nothing whatever about
 * how they got up to speed. Easing and corner-braking used to redistribute position
 * inside that window; both were invented, both put the visible slowdown somewhere the
 * data never claimed it was, and on a three-second leg the invention was most of the
 * motion. Uniform arc-per-unit-time is the only reading the record supports, and it is
 * the one that stays true when the record is somebody else's.
 */

import type { MoveSegment, Vec3 } from '../contracts/replay'

export function lerp(a: number, b: number, u: number): number {
  return a + (b - a) * u
}

export function clamp01(u: number): number {
  return u < 0 ? 0 : u > 1 ? 1 : u
}

export function distance(a: Vec3, b: Vec3): number {
  const dx = b[0] - a[0]
  const dy = b[1] - a[1]
  const dz = b[2] - a[2]
  return Math.sqrt(dx * dx + dy * dy + dz * dz)
}

/** Cumulative arc lengths along a polyline. `out[i]` is the distance from the start to point i. */
export function cumulativeLengths(path: Vec3[]): number[] {
  const out = new Array<number>(path.length)
  out[0] = 0
  for (let i = 1; i < path.length; i += 1) {
    out[i] = out[i - 1] + distance(path[i - 1], path[i])
  }
  return out
}

/**
 * Sample a polyline at normalized arc length `u` in [0,1].
 * Falls back to the straight segment when there is no usable path.
 */
export function samplePath(path: Vec3[] | undefined, from: Vec3, to: Vec3, u: number): Vec3 {
  const c = clamp01(u)
  if (!path || path.length < 2) {
    return [lerp(from[0], to[0], c), lerp(from[1], to[1], c), lerp(from[2], to[2], c)]
  }

  const lengths = cumulativeLengths(path)
  const total = lengths[lengths.length - 1]
  if (total <= 0) {
    return [path[0][0], path[0][1], path[0][2]]
  }

  const target = c * total
  // Binary search for the segment containing `target`.
  let lo = 0
  let hi = lengths.length - 1
  while (lo < hi - 1) {
    const mid = (lo + hi) >> 1
    if (lengths[mid] <= target) lo = mid
    else hi = mid
  }

  const segLen = lengths[hi] - lengths[lo]
  const segU = segLen > 0 ? (target - lengths[lo]) / segLen : 0
  const a = path[lo]
  const b = path[hi]
  return [lerp(a[0], b[0], segU), lerp(a[1], b[1], segU), lerp(a[2], b[2], segU)]
}

/**
 * Fraction of the move elapsed at absolute time `t`.
 *
 * Also the fraction of the *arc* covered: one leg, one speed. The event says a machine
 * left here and arrived there over this many milliseconds, and that is the whole of what
 * it says.
 */
export function moveProgress(move: MoveSegment, t: number): number {
  const span = move.endTs - move.startTs
  if (span <= 0) return 1
  return clamp01((t - move.startTs) / span)
}

/**
 * The vertex pair a timeline brackets `elapsed` with, and how far between them: `i` is the
 * segment from vertex i to i+1. A segment of zero duration is passed through, never sat in.
 */
function timelineSegment(timeline: number[], elapsed: number): { i: number; u: number } {
  const last = timeline.length - 1
  if (elapsed <= timeline[0]) return { i: 0, u: 0 }
  if (elapsed >= timeline[last]) return { i: last - 1, u: 1 }
  let lo = 0
  let hi = last
  while (lo < hi - 1) {
    const mid = (lo + hi) >> 1
    if (timeline[mid] <= elapsed) lo = mid
    else hi = mid
  }
  const span = timeline[hi] - timeline[lo]
  return { i: lo, u: span > 0 ? (elapsed - timeline[lo]) / span : 1 }
}

/** A timeline the path can be walked by: one entry per vertex, at least one segment. */
function timed(move: MoveSegment): move is MoveSegment & { path: Vec3[]; timeline: number[] } {
  return !!move.timeline && !!move.path && move.path.length >= 2 && move.timeline.length === move.path.length
}

/**
 * Actor position along its move at absolute time `t`.
 *
 * By the timeline when the producer planned one — waits included, each moving segment at its
 * own pace — and uniformly along the arc when it did not.
 */
export function positionAt(move: MoveSegment, t: number): Vec3 {
  if (timed(move)) {
    const { i, u } = timelineSegment(move.timeline, t - move.startTs)
    const a = move.path[i]
    const b = move.path[i + 1]
    return [lerp(a[0], b[0], u), lerp(a[1], b[1], u), lerp(a[2], b[2], u)]
  }
  return samplePath(move.path, move.from, move.to, moveProgress(move, t))
}

/**
 * Facing angle (radians about +Y) along the move at `t`, derived from the local
 * direction of travel so equipment points where it is going.
 */
export function headingAt(move: MoveSegment, t: number): number | undefined {
  if (timed(move)) {
    // The segment being driven; while waiting, the one that brought the actor here (it
    // keeps facing the way it came), or failing that the one it will leave by.
    const { i } = timelineSegment(move.timeline, t - move.startTs)
    const p = move.path
    const along = (k: number) => {
      const dx = p[k + 1][0] - p[k][0]
      const dz = p[k + 1][2] - p[k][2]
      return Math.abs(dx) < 1e-6 && Math.abs(dz) < 1e-6 ? undefined : Math.atan2(dx, dz)
    }
    for (let k = i; k >= 0; k -= 1) {
      const heading = along(k)
      if (heading !== undefined) return heading
    }
    for (let k = i + 1; k < p.length - 1; k += 1) {
      const heading = along(k)
      if (heading !== undefined) return heading
    }
    return undefined
  }
  const u = moveProgress(move, t)
  const eps = 0.01
  const a = samplePath(move.path, move.from, move.to, Math.max(0, u - eps))
  const b = samplePath(move.path, move.from, move.to, Math.min(1, u + eps))
  const dx = b[0] - a[0]
  const dz = b[2] - a[2]
  if (Math.abs(dx) < 1e-6 && Math.abs(dz) < 1e-6) return undefined
  return Math.atan2(dx, dz)
}
