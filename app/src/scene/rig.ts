/**
 * Where an articulated rig's two halves point, as a pure function of its move and `t`.
 *
 * The event log states one position for a truck — the trailer's rear doors — and the path
 * it followed. A semi does not bend in the data, but it bends in life, and a rig that
 * swings round a yard corner as one rigid 16 m plank reads as wrong at a glance. So the
 * hinge is read off the same path. Driving forward, the tractor is where the rear doors are
 * going to be a kingpin's length along it, the trailer lies from its doors to that kingpin,
 * and the tractor faces from the kingpin toward its steer axle further along: the classic
 * follow-the-path approximation of a trailer tracking its tractor. Backing is the other way
 * round — the trailer leads and is steered from behind — and is posed from the curvature of
 * the doors' own path (`backing`). Nothing in either depends on the previous frame: seek,
 * play and scrub-back give the same pose.
 *
 * Forward, the bend eases in over the first kingpin-length of a move and out over the last. A driver
 * finishes a manoeuvre straight: a rig that has backed into a yard bay round a curve stands
 * square in it, and reading the hinge straight off the curve left every parked rig slightly
 * jackknifed. Easing is a function of distance along the move, not of time spent, so it is
 * as pure as the rest.
 */

import { cumulativeLengths, moveProgress } from '../runtime/motion'
import type { MoveSegment, Vec3 } from '../contracts/replay'

/**
 * The articulated rig, rear doors to front bumper, in metres. The model is scaled to this
 * and nothing else, so its trailer and tractor keep the proportions the modeller gave them
 * while the whole rig occupies the length the yard and docks were laid out for.
 */
export const RIG_LENGTH_M = 15.9
/** How far short of the dock wall a rig stands: its anchor is here, its rear doors 0.4 m on. */
export const RIG_DOCK_GAP = 0.4

/**
 * The rig's hinge, measured on the model: the kingpin sits over the middle of the
 * tractor's drive tandem, 9.35 m ahead of the trailer's rear doors once scaled, and the
 * steer axle 5.7 m ahead of that.
 */
export const KINGPIN_FROM_REAR_M = 9.35
export const STEER_FROM_KINGPIN_M = 5.7

/**
 * The two halves' footprints, measured on the model and taken from the anchor's frame:
 * the trailer from its doors to just past the kingpin, the tractor from behind its drive
 * tandem to the bumper. Kept here, beside the hinge, so the fidelity harness checks the
 * rig the scene draws rather than a rigid plank.
 */
export const TRAILER_BOX = { from: RIG_DOCK_GAP, to: RIG_DOCK_GAP + 9.96, width: 2.6 }
export const TRACTOR_BOX = { back: 1.1, ahead: RIG_LENGTH_M - KINGPIN_FROM_REAR_M, width: 2.5 }

export interface RigPose {
  /** Yaw of the trailer, doors to kingpin; the same convention as `headingAt`. */
  trailerYaw: number
  /** Yaw of the tractor, kingpin to steer axle. */
  tractorYaw: number
  /** The kingpin in world space, where the tractor is drawn from. */
  kingpin: Vec3
}

/** A point `arc` metres along the path, carried straight on past either end. */
function along(points: Vec3[], lengths: number[], arc: number): Vec3 {
  const n = points.length
  const total = lengths[n - 1]
  let i = 1
  if (arc >= total) i = n - 1
  else if (arc > 0) while (i < n - 1 && lengths[i] < arc) i += 1
  const a = points[i - 1]
  const b = points[i]
  const seg = lengths[i] - lengths[i - 1] || 1
  const u = (arc - lengths[i - 1]) / seg
  return [a[0] + (b[0] - a[0]) * u, a[1] + (b[1] - a[1]) * u, a[2] + (b[2] - a[2]) * u]
}

/** `a` turned toward `b` by `k`, the short way round. */
const turnToward = (a: number, b: number, k: number) => a + (Math.atan2(Math.sin(b - a), Math.cos(b - a))) * k

const yawOf = (from: Vec3, to: Vec3, fallback: number) => {
  const dx = to[0] - from[0]
  const dz = to[2] - from[2]
  return Math.abs(dx) < 1e-6 && Math.abs(dz) < 1e-6 ? fallback : Math.atan2(dx, dz)
}

/**
 * Half the span, in metres, the doors' heading and curvature are read over. Narrower and the
 * polyline's vertices show through as a flickering hinge (tractor 44°/m at 1.5 m); wider and
 * the window reaches round the first bend from the gear change, so the rig kinks the instant
 * it stops going forward (7° at 3.5 m, 12° at 4.5 m, against under 1° here).
 */
const BACKING_WINDOW_M = 2.5

/**
 * Backing, the trailer leads and the tractor steers it from behind. A trailer's rear runs
 * along its own length, so the trailer lies tangent to the doors' path; turning it takes the
 * hinge pushed sideways, which puts the tractor at atan(kingpin × curvature) to it. The bend
 * therefore appears where the path curves, from the first metre, and goes where it
 * straightens. Following where the doors had been instead held the rig rigid for a kingpin's
 * length — the trailer slewing up to 43° across its own track — and then kinked it hardest
 * after the curve had finished. The bend fades over the last window so a rig stops square
 * whatever the path's final metres do.
 */
function backing(anchor: Vec3, points: Vec3[], lengths: number[], s: number, total: number, kingpinM: number): RigPose {
  const w = BACKING_WINDOW_M
  const behind = along(points, lengths, s - w)
  const here = along(points, lengths, s)
  const ahead = along(points, lengths, s + w)
  // The rig faces back the way its doors came.
  const trailerYaw = yawOf(ahead, behind, 0)
  const d = yawOf(here, ahead, 0) - yawOf(behind, here, 0)
  const turn = Math.atan2(Math.sin(d), Math.cos(d))
  const hitch = Math.atan((kingpinM * turn) / w) * Math.min(1, Math.max(0, (total - s) / w))
  return {
    trailerYaw,
    tractorYaw: trailerYaw - hitch,
    kingpin: [anchor[0] + Math.sin(trailerYaw) * kingpinM, anchor[1], anchor[2] + Math.cos(trailerYaw) * kingpinM],
  }
}

/**
 * The rig's pose. `facing` is the yaw the scene would otherwise draw (heading, turned round
 * when reversing), used as-is when there is no path to read a bend from.
 */
export function rigPose(
  anchor: Vec3,
  facing: number,
  move: MoveSegment | undefined,
  reversing: boolean,
  t: number,
  kingpinM: number,
  steerM: number,
): RigPose {
  const straight = (): RigPose => ({
    trailerYaw: facing,
    tractorYaw: facing,
    kingpin: [anchor[0] + Math.sin(facing) * kingpinM, anchor[1], anchor[2] + Math.cos(facing) * kingpinM],
  })
  if (!move) return straight()
  const points = move.path && move.path.length >= 2 ? move.path : [move.from, move.to]
  const lengths = cumulativeLengths(points)
  const total = lengths[lengths.length - 1]
  if (total < 1e-6) return straight()
  const s = moveProgress(move, t) * total
  if (reversing) return backing(anchor, points, lengths, s, total, kingpinM)
  // Forward, the tractor leads along the path and the trailer follows it.
  const kingpin = along(points, lengths, s + kingpinM)
  const steer = along(points, lengths, s + kingpinM + steerM)
  // Straight is the direction of travel at the doors.
  const here = along(points, lengths, s - 0.5)
  const ahead = along(points, lengths, s + 0.5)
  const straightYaw = yawOf(here, ahead, facing)
  const bend = Math.min(1, Math.max(0, Math.min(s, total - s) / kingpinM))
  const trailerYaw = turnToward(straightYaw, yawOf(anchor, kingpin, facing), bend)
  const tractorYaw = turnToward(straightYaw, yawOf(kingpin, steer, trailerYaw), bend)
  // The path only says which way the trailer points. Round a bend the chord to that point
  // is shorter than the trailer, so the hinge is put a trailer's length out along it.
  return {
    trailerYaw,
    tractorYaw,
    kingpin: [anchor[0] + Math.sin(trailerYaw) * kingpinM, anchor[1], anchor[2] + Math.cos(trailerYaw) * kingpinM],
  }
}
