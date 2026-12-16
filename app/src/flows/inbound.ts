/**
 * Inbound flow — unload, receipt and directed putaway.
 *
 * Owns what happens to freight once a trailer is at a door; the trailer itself
 * belongs to the yard flow.
 */

import type { EventType, FlowModule, ReducerSlice } from '../contracts/replay'
import { applyMotion, creditHandling, mergeMeta } from './shared'

const EVENT_TYPES = [
  'UNLOAD_START',
  'UNLOAD_END',
  'RECEIPT_SCAN',
  'PUTAWAY_ASSIGN',
  'PUTAWAY_MOVE',
  'PUTAWAY_CONFIRM',
] as const satisfies readonly EventType[]

const reduce: ReducerSlice = (draft, e, ctx) => {
  switch (e.type) {
    case 'UNLOAD_START': {
      const actor = applyMotion(draft, e, ctx)
      if (actor) mergeMeta(actor, { activity: `Unloading ${e.refs.trailerId ?? ''}`.trim() })
      return
    }

    case 'UNLOAD_END': {
      const actor = e.actorId ? draft.actors[e.actorId] : undefined
      if (actor) mergeMeta(actor, { activity: 'Unload complete' })
      return
    }

    case 'RECEIPT_SCAN': {
      // Freight becomes on-hand at the receiving location. Nothing may be put away
      // or picked before this lands — the generator's causal gate guarantees it.
      // The event *is* the pallet's journey off the trailer: the actor is the unit load,
      // and it comes to rest on the receiving floor until putaway takes it.
      const sku = e.refs.sku
      const qty = e.payload?.qty ?? 0
      const actor = applyMotion(draft, e, ctx)
      if (actor) mergeMeta(actor, { activity: `Received ${qty} × ${sku ?? 'unit'}` })
      return
    }

    case 'PUTAWAY_ASSIGN': {
      const actor = applyMotion(draft, e, ctx)
      if (actor) {
        mergeMeta(actor, { activity: `Putaway to ${e.toLoc ?? 'reserve'}` })
      }
      return
    }

    case 'PUTAWAY_MOVE': {
      const actor = applyMotion(draft, e, ctx)
      if (actor) {
        actor.carrying = true
        // The hoist is data: rise on arrival at the bay, descend so the mast is down at
        // confirm. During the haul itself the mast is down, as it would be.
        const level = e.toLoc ? ctx.master.locations[e.toLoc]?.level : undefined
        if (level !== undefined) actor.lift = level
        actor.liftRiseAt = e.ts + (e.durMs ?? 0)
        actor.liftHoistMs = e.payload?.hoistMs as number | undefined
        actor.liftDownAt = e.payload?.downAt as number | undefined
      }
      // The pallet rides the truck for the haul rather than travelling its own path.
      const lpn = e.refs.lpn
      if (lpn && e.actorId && draft.actors[lpn]) draft.actors[lpn].carriedBy = e.actorId
      return
    }

    case 'PUTAWAY_CONFIRM': {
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
        actor.liftRiseAt = undefined
        actor.liftHoistMs = undefined
        actor.liftDownAt = undefined
        mergeMeta(actor, { activity: 'Putaway confirmed' })
      }

      // The pallet is now rack inventory, and the racks are drawn from inventory. Leaving
      // the actor behind would double-count it *and* draw it in the wrong place: a rack
      // position is the operator's stand point, 2 m out from the block centre, while the
      // racking itself ends at 1.2 m — so a pallet parked "at" its reserve position hung
      // 0.8 m clear of the beams in mid-air. Freight actors are unit loads in motion or
      // waiting on the floor; stored stock is inventory.
      const lpn = e.refs.lpn
      const unit = lpn ? draft.actors[lpn] : undefined
      if (unit) {
        unit.carriedBy = undefined
        // Settle where it physically is. Clearing the ride link resolves the pallet back
        // to its dormant pos — the receiving spot, a building away — for the one frame
        // between this event and its retirement, which read as a 147 m snap-back.
        if (e.toLoc) unit.pos = ctx.posOf(e.toLoc)
        unit.visibleUntil = e.ts
      }
      return
    }

    default:
      return
  }
}

export const inbound: FlowModule = {
  id: 'inbound',
  eventTypes: EVENT_TYPES,
  reduce,
}
