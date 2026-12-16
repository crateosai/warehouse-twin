import { IMPORTED_OPERATOR_IDLE_GRACE_MS } from '../contracts/observation-window'
import type { Actor, Vec3 } from '../contracts/replay'

export { IMPORTED_OPERATOR_IDLE_GRACE_MS }
export { presenceIsTaskObserved } from '../config/traits'

/** Fog must frame the carried facility, not assume the synthetic building's dimensions. */
export function facilityFogRange(size: Vec3, imported: boolean): [number, number] {
  if (!imported) return [260, 720]
  const span = Math.max(...size)
  return [span * 1.2, span * 4]
}


/**
 * Symbolic marker scale for active imported operators.
 *
 * People remain physically sized; the marker grows with the carried footprint so an
 * agent or operator can still locate work in a 500 m schematic overview. It is capped to
 * avoid turning a sparse future facility into a field of oversized beacons.
 */
export function importedOperatorMarkerScale(size: Vec3): number {
  return Math.max(1, Math.min(3.2, Math.max(size[0], size[2]) / 180))
}

export function actorVisibleInScene(actor: Actor, t: number, activeWorkOnly = false): boolean {
  if (!actor.visible) return false
  if (!activeWorkOnly) return true
  const operator = actor.kind === 'WORKER' || actor.kind === 'PICK_CART' || actor.kind === 'ORDER_PICKER' ||
    actor.kind === 'FORKLIFT' || actor.kind === 'PALLET_JACK' ||
    actor.kind === 'REACH_TRUCK' || actor.kind === 'DOUBLE_FORKLIFT' || actor.kind === 'AMR'
  if (!operator) {
    // Imported inventory snapshots are already represented by rack contents. Rendering
    // every inferred tote/case/pallet that has ever appeared both double-counts that state
    // visually and makes a late-day seek scale with the day's cumulative population.
    // Keep freight only while it is actively carried. Trucks remain visible only while a
    // movement interval supports their presence.
    if (actor.kind === 'TRUCK') return !!actor.move && t < actor.move.endTs + IMPORTED_OPERATOR_IDLE_GRACE_MS
    return !!actor.carriedBy
  }
  if (actor.observedUntil !== undefined) return t < actor.observedUntil
  if (!actor.move) return false
  return t < actor.move.endTs + IMPORTED_OPERATOR_IDLE_GRACE_MS
}
