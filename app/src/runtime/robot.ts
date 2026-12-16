/**
 * A robot's state at an instant.
 *
 * The fold keeps the state a robot's last event set, and when a timed one ends. The state at t
 * follows from those, so a scrubbed replay shows exactly what the log says at that instant: a
 * robot whose move has ended, or whose person has finished with it, is waiting until its next
 * event says otherwise.
 */

import type { Actor, AmrState } from '../contracts/replay'

const TIMED: ReadonlySet<AmrState> = new Set(['serve', 'induct', 'unload'])

export function robotStateAt(actor: Actor, t: number): AmrState {
  const state = actor.amrState ?? 'idle'
  if (state === 'travel') return actor.move && t < actor.move.endTs ? 'travel' : 'wait'
  if (TIMED.has(state) && actor.amrStateUntil !== undefined && t >= actor.amrStateUntil) return 'wait'
  return state
}
