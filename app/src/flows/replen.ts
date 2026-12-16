/**
 * Replenishment flow — reserve down to the forward pick faces.
 *
 * Triggered in the generator by the slotting minimums; here it is
 * just another projection of the event log. Continuous background activity that
 * makes the storage zone feel alive between waves.
 */

import type { EventType, FlowModule, ReducerSlice } from '../contracts/replay'
import { applyMotion, creditHandling, ensureActor, mergeMeta } from './shared'

const EVENT_TYPES = [
  'REPLEN_ASSIGN',
  'REPLEN_MOVE',
  'REPLEN_CONFIRM',
] as const satisfies readonly EventType[]

const reduce: ReducerSlice = (draft, e, ctx) => {
  switch (e.type) {
    case 'REPLEN_ASSIGN': {
      const actor = applyMotion(draft, e, ctx)
      if (actor) {
        mergeMeta(actor, { activity: `Replen to ${e.toLoc ?? 'face'}` })
        // The pull-down: mast up on arrival at the reserve bay, down again before the
        // carry to the face begins. All three numbers come from the event.
        const level = e.payload?.level as number | undefined
        if (level) {
          actor.lift = level
          actor.liftRiseAt = e.ts + (e.durMs ?? 0)
          actor.liftHoistMs = e.payload?.hoistMs as number | undefined
          actor.liftDownAt = e.payload?.downAt as number | undefined
        }
      }
      return
    }

    case 'REPLEN_MOVE': {
      const actor = applyMotion(draft, e, ctx)
      if (actor) {
        actor.carrying = true
        // Travelling to the face with the pallet at floor height: the pull-down finished
        // before departure, so no lift fields survive onto this leg.
        actor.lift = 0
        actor.liftRiseAt = undefined
        actor.liftHoistMs = undefined
        actor.liftDownAt = undefined
      }
      // The pallet coming down is a real unit load and rides the truck. The received
      // pallet actor retired into inventory at putaway, so replen re-materialises one for
      // the trip: without it a reach truck "replenishing" carried nothing at all.
      const lpn = e.refs.lpn
      if (lpn && e.actorId && e.fromLoc) {
        const pallet = ensureActor(draft, lpn, 'PALLET', ctx.posOf(e.fromLoc))
        pallet.visible = true
        pallet.carriedBy = e.actorId
        pallet.carriedSlot = 0
      }
      return
    }

    case 'REPLEN_CONFIRM': {
      const qty = e.payload?.qty ?? 0
      creditHandling(draft, ctx, {
        locId: e.toLoc,
        units: qty,
        travelMs: e.payload?.travelMs as number | undefined,
        handleMs: e.payload?.handleMs as number | undefined,
      })
      const actor = e.actorId ? draft.actors[e.actorId] : undefined
      if (actor) {
        actor.carrying = false
        actor.lift = 0
        mergeMeta(actor, { activity: 'Replen confirmed' })
      }
      // Goods are on the face; the pallet is face inventory now, same rule as putaway.
      const pallet = e.refs.lpn ? draft.actors[e.refs.lpn] : undefined
      if (pallet) {
        pallet.carriedBy = undefined
        // Same settle-where-it-is rule as putaway: no snap-back frame.
        if (e.toLoc) pallet.pos = ctx.posOf(e.toLoc)
        pallet.visibleUntil = e.ts
      }
      return
    }

    default:
      return
  }
}

export const replen: FlowModule = {
  id: 'replen',
  eventTypes: EVENT_TYPES,
  reduce,
}
