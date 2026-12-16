/** Pure presentation projections. Operational positions and timing remain owned by the replay. */
import { cumulativeLengths, distance, moveProgress } from '../runtime/motion'
import { displayPos } from '../runtime/reduce'
import type { Actor } from '../contracts/replay'

export function motionPhase(actor: Actor, at: number): { distance: number; walking: boolean } {
  const move = actor.move
  if (!move) return { distance: 0, walking: false }
  const path = move.path && move.path.length > 1 ? move.path : [move.from, move.to]
  const lengths = cumulativeLengths(path)
  let traveled = lengths[lengths.length - 1] * moveProgress(move, at)
  let moving = at > move.startTs && at < move.endTs
  if (move.timeline && move.timeline.length === path.length) {
    const elapsed = at - move.startTs
    let i = 0
    while (i + 1 < move.timeline.length - 1 && move.timeline[i + 1] <= elapsed) i++
    const duration = move.timeline[i + 1] - move.timeline[i]
    const u = duration > 0 ? Math.max(0, Math.min(1, (elapsed - move.timeline[i]) / duration)) : 1
    traveled = lengths[i] + distance(path[i], path[i + 1]) * u
    moving = moving && duration > 0 && lengths[i + 1] > lengths[i]
  }
  return { distance: traveled, walking: moving }
}

export function actorDiffers(actor: Actor, other?: Actor): boolean {
  if (!other || actor.visible !== other.visible || actor.carriedBy !== other.carriedBy || actor.carrying !== other.carrying || actor.lift !== other.lift) return true
  const a = displayPos(actor), b = displayPos(other)
  return Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]) > 0.5
}
export function roofOpacity(distance: number, span: number): number {
  const u = Math.max(0, Math.min(1, (distance / Math.max(1, span) - 1.5) / 1.2))
  return u * u * (3 - 2 * u)
}
