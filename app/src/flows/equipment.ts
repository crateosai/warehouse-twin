/**
 * Equipment flow — powered units returning to their charge bays.
 *
 * The smallest flow in the registry, and the one that most changes what the building
 * looks like: without it, every unit stops where its last task ended and stands there,
 * so by mid-afternoon the aisles are full of parked equipment that other units drive
 * through. One event type, one motion, no inventory effect.
 */

import type { EventType, FlowModule, ReducerSlice } from '../contracts/replay'
import { applyMotion, mergeMeta } from './shared'

const EVENT_TYPES = ['EQUIPMENT_PARK', 'EQUIPMENT_STATE'] as const satisfies readonly EventType[]

const reduce: ReducerSlice = (draft, e, ctx) => {
  if (e.type === 'EQUIPMENT_STATE') {
    const state = e.payload?.equipmentState
    if (e.refs.componentId && state) draft.equipmentStates.set(e.refs.componentId, { state, reason: e.payload?.reason })
    return
  }
  if (e.type !== 'EQUIPMENT_PARK') return

  const actor = applyMotion(draft, e, ctx)
  if (!actor) return

  // Parking is the one move a unit makes empty and with the forks down, which is what
  // makes it readable as "off task" rather than "carrying something somewhere".
  actor.carrying = false
  actor.lift = 0
  // A robot parking or stepping clear has no job: its light shows idle.
  if (actor.kind === 'AMR') {
    actor.amrState = 'idle'
    actor.amrStateUntil = undefined
  }
  // Two different moves share this event type, and calling both "to charge" was a small
  // lie on screen: a picker stepping off an induct so the next one can use it is not going
  // to the charge bank, and the card said they were.
  const aside = e.payload?.reason === 'step-aside'
  mergeMeta(actor, {
    activity: aside ? 'Stepping clear' : `To charge ${e.toLoc ?? ''}`.trim(),
  })
}

export const equipment: FlowModule = {
  id: 'equipment',
  eventTypes: EVENT_TYPES,
  reduce,
}
