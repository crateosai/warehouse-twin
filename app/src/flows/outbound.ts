/**
 * Outbound flow — wave release through pick, pack and ship.
 *
 * `payload.pickType` selects one of three outbound variants.
 *   EACH   — units picked into a tote, tote to pack, cartonize, ship
 *   CASE   — cases picked onto a pallet across many faces, then staging/ship
 *   PALLET — a full pallet pulled from reserve straight to staging/ship
 */

import type { EventType, FlowModule, ReducerSlice, ServiceLevel, WaveStat } from '../contracts/replay'
import { completesPickLine, SERVICE_LEVELS } from '../contracts/replay'
import {
  applyCommonMeta,
  applyMotion,
  creditHandling,
  ensureActor,
  mergeMeta,
  serviceOf,
} from './shared'

const EVENT_TYPES = [
  'WAVE_RELEASE',
  'PICK_ASSIGN',
  'PICK_MOVE',
  'PICK_CONFIRM',
  'TOTE_TO_PACK',
  'PACK_START',
  'CARTONIZE',
  'PACK_COMPLETE',
  'LOAD_START',
  'LOAD_SCAN',
  'SHIP_CONFIRM',
  'PALLETIZE',
  'CONVEY',
] as const satisfies readonly EventType[]

function emptyWave(id: string, releasedAt: number): WaveStat {
  const byService = {} as WaveStat['byService']
  for (const level of SERVICE_LEVELS) {
    byService[level] = { planned: 0, done: 0 }
  }
  return { id, releasedAt, planned: 0, picked: 0, packed: 0, ready: 0, shipped: 0, byService }
}

function wave(draft: Parameters<ReducerSlice>[0], waveId: string | undefined, ts: number) {
  if (!waveId) return undefined
  return (draft.waves[waveId] ??= emptyWave(waveId, ts))
}

const reduce: ReducerSlice = (draft, e, ctx) => {
  switch (e.type) {
    case 'WAVE_RELEASE': {
      const waveId = e.refs.waveId
      if (!waveId) return
      const stat = emptyWave(waveId, e.ts)
      stat.planned = e.payload?.plannedLines ?? 0
      const planned = e.payload?.plannedByService
      if (planned) {
        for (const level of SERVICE_LEVELS) {
          stat.byService[level].planned = planned[level] ?? 0
        }
      }
      draft.waves[waveId] = stat
      return
    }

    case 'PICK_ASSIGN': {
      const actor = applyMotion(draft, e, ctx)
      if (actor) {
        actor.service = serviceOf(e, ctx) ?? actor.service
        mergeMeta(actor, {
          activity: `Picking ${e.payload?.pickType ?? 'EACH'} · ${e.refs.orderId ?? ''}`.trim(),
          pickType: e.payload?.pickType,
        })
      }
      return
    }

    case 'PICK_MOVE': {
      const actor = applyMotion(draft, e, ctx)
      // A case's own move is the short one out of the racking; after that it rides the
      // load being built. `applyMotion` clears the link, so the ride is re-established
      // here and the scene resolves case -> pallet -> machine each frame.
      const parent = e.payload?.parent
      if (actor && typeof parent === 'string') {
        actor.carriedBy = parent
        actor.carriedSlot = typeof e.payload?.slot === 'number' ? e.payload.slot : 0
      }
      return
    }

    case 'PICK_CONFIRM': {
      const qty = e.payload?.qty ?? 0
      const sku = e.refs.sku
      const service = serviceOf(e, ctx)
      if (e.fromLoc) {
        // Visits, not units. A case pick moves five times the units of an each pick, so
        // scaling on quantity made the eight case aisles the whole range and washed the
        // fourteen each-pick aisles out to nothing — they looked dead when they were
        // being picked 173-210 times each. Pick density is how often a location is
        // visited, which is what drives labour and congestion, and it is the question
        // the overlay is actually asked.
        draft.pickDensity[e.fromLoc] = (draft.pickDensity[e.fromLoc] ?? 0) + 1
      }
      creditHandling(draft, ctx, {
        locId: e.fromLoc,
        units: qty,
        travelMs: e.payload?.travelMs as number | undefined,
        handleMs: e.payload?.handleMs as number | undefined,
      })
      if (completesPickLine(e)) {
        draft.totals.linesPicked += 1
        const stat = wave(draft, e.refs.waveId, e.ts)
        if (stat) {
          stat.picked += 1
          if (service) stat.byService[service].done += 1
        }
      }

      // Picked into a robot: the person carries nothing, and the unit rides the
      // robot, in the slot its order was inducted into.
      const robot = typeof e.payload?.robot === 'string' ? e.payload.robot : undefined
      const cart = typeof e.payload?.cart === 'string' ? e.payload.cart : undefined
      const stationPick = e.payload?.inventoryFrom !== undefined
      const actor = e.actorId ? draft.actors[e.actorId] : undefined
      if (actor) {
        actor.carrying = !robot && !cart && !stationPick
        if (service) actor.service = service
        applyCommonMeta(actor, e, ctx)
        mergeMeta(actor, { activity: `Picked ${qty} × ${sku ?? 'unit'}${robot ? ` into ${robot}` : ''}` })
      }
      if (robot) {
        // What the robot's and the associate's cards read: this mission's lines and units,
        // the day's wait at a bay for a person, the associate's zone and the day's lines.
        const bot = draft.actors[robot]
        if (bot) {
          mergeMeta(bot, {
            missionLines: Number(bot.meta?.missionLines ?? 0) + 1,
            missionUnits: Number(bot.meta?.missionUnits ?? 0) + qty,
            waitedMs: Number(bot.meta?.waitedMs ?? 0) + Number(e.payload?.robotWaitMs ?? 0),
          })
        }
        if (actor) {
          mergeMeta(actor, { robotZone: e.payload?.zone, robotLines: Number(actor.meta?.robotLines ?? 0) + 1 })
        }
      }

      // The unit load exists from its first pick and rides the picker's machine. Before
      // this, a tote only came into being at hand-off — freight appearing out of thin air
      // at the end of a tour, then travelling with no carrier.
      const lpn = e.refs.lpn
      if (lpn && e.actorId && e.fromLoc && !stationPick && !cart) {
        const unit = ensureActor(
          draft,
          lpn,
          lpn.startsWith('TOTE') ? 'TOTE' : 'PALLET',
          ctx.posOf(e.fromLoc),
        )
        unit.visible = true
        unit.carriedBy = robot ?? e.actorId
        if (robot && typeof e.payload?.slot === 'number') unit.carriedSlot = e.payload.slot
        if (robot) mergeMeta(unit, { linesPicked: Number(unit.meta?.linesPicked ?? 0) + 1 })
        if (service) unit.service = service
      }
      return
    }

    case 'TOTE_TO_PACK': {
      const actor = applyMotion(draft, e, ctx)
      if (actor) {
        actor.carrying = true
        mergeMeta(actor, { activity: 'Tote to pack' })
      }
      return
    }

    case 'PACK_START': {
      const actor = applyMotion(draft, e, ctx)
      if (actor) mergeMeta(actor, { activity: 'Packing' })
      return
    }

    case 'CARTONIZE': {
      // A carton is an actor in its own right: it spawns here, rides the sorter,
      // and despawns after SHIP_CONFIRM.
      const cartonId = e.payload?.cartonId ?? e.refs.lpn
      const service = serviceOf(e, ctx)
      if (cartonId && e.toLoc) {
        const carton = ensureActor(draft, cartonId, 'CARTON', ctx.posOf(e.toLoc))
        carton.visible = true
        if (typeof e.payload?.cart === 'string') {
          carton.carriedBy = undefined
          carton.carriedSlot = undefined
          carton.pos = [...ctx.posOf(e.toLoc)]
        }
        carton.service = service
        applyCommonMeta(carton, e, ctx)
        mergeMeta(carton, { activity: 'Cartonized', cartonDims: e.payload?.cartonDims })
      }
      draft.totals.cartonsBuilt += 1
      const stat = wave(draft, e.refs.waveId, e.ts)
      if (stat) stat.packed += 1
      return
    }

    case 'CONVEY': {
      // A closed carton riding the takeaway belt from a station, over the main aisle, to
      // its carrier's divert. Its own move, like the one onto a pallet after it.
      const actor = applyMotion(draft, e, ctx)
      if (actor) {
        actor.carrying = false
        if (actor.move) actor.move.conveyor = true
        mergeMeta(actor, { activity: 'On the belt' })
      }
      return
    }

    case 'PACK_COMPLETE': {
      // The packer is *placed* here, not just looked up. Every event a packer owns
      // describes something happening to a tote or a carton, so nothing ever created the
      // packer as an actor and the pack stations ran unmanned all day — four people on
      // the roster, in the ledger, and nowhere on the floor. An actor exists because an
      // event put it somewhere; a worker whose events are all about other things needs
      // one of them to say where they are.
      const actor = applyMotion(draft, e, ctx)
      if (actor) {
        actor.carrying = false
        mergeMeta(actor, { activity: 'Pack complete' })
      }

      // The tote was emptied into the carton, so it leaves the floor here. Without this
      // every tote ever picked stays visible for the rest of the replay — the population
      // only ever grows and the real activity drowns in parked boxes.
      const tote = e.payload?.parentLpn
      if (typeof tote === 'string') {
        const toteActor = draft.actors[tote]
        if (toteActor) {
          toteActor.visible = false
          toteActor.move = undefined
          toteActor.renderPos = undefined
        }
      }
      creditHandling(draft, ctx, {
        locId: e.fromLoc ?? e.toLoc,
        units: e.payload?.qty ?? 0,
        handleMs: e.payload?.handleMs as number | undefined,
      })
      const stat = wave(draft, e.refs.waveId, e.ts)
      if (stat) stat.ready += 1
      return
    }

    case 'LOAD_START':
    case 'LOAD_SCAN': {
      const actor = applyMotion(draft, e, ctx)
      if (actor) mergeMeta(actor, { activity: `Loading ${e.refs.loadId ?? ''}`.trim() })
      return
    }

    case 'SHIP_CONFIRM': {
      // The unit load leaves the building: hide its actor rather than leaking it.
      const cartonId = e.payload?.cartonId ?? e.refs.lpn
      if (cartonId) {
        const carton = draft.actors[cartonId]
        if (carton) {
          carton.visible = false
          carton.move = undefined
        }
      }
      draft.totals.ordersShipped += 1
      const stat = wave(draft, e.refs.waveId, e.ts)
      if (stat) stat.shipped += 1
      return
    }

    case 'PALLETIZE': {
      const actor = applyMotion(draft, e, ctx)
      if (actor) {
        // A machine's trip to a pallet stand is empty: it carries only from the stand to
        // staging. Marking the empty trip as carrying drew a pallet on its forks that was
        // not there, because the scene stands in a load for a carry with no freight.
        const toStaging = e.toLoc !== undefined && ctx.master.locations[e.toLoc]?.type === 'STAGE'
        if (e.payload?.kind !== 'CARTON') actor.carrying = !e.payload?.equipment || toStaging
        mergeMeta(actor, {
          activity: e.payload?.equipment
            ? toStaging
              ? 'Pallet to staging'
              : 'To pallet stand'
            : e.payload?.kind === 'CARTON'
              ? 'Onto the pallet'
              : `Pallet of ${e.payload?.cartons ?? 0} to staging`,
        })
        // A pallet built in layers keeps its height on the forks: the height it says it
        // stands, where it says, else its layers at the drawn carton's height.
        if (typeof e.payload?.layers === 'number') mergeMeta(actor, { layers: e.payload.layers })
        if (typeof e.payload?.stackHeight === 'number') mergeMeta(actor, { stackHeight: e.payload.stackHeight })
        if (Array.isArray(e.payload?.stackFootprint)) mergeMeta(actor, { stackFootprint: e.payload.stackFootprint })
        // A carton on a pallet lies at the size its event gives it, so the stack it stands in
        // is the stack that was built.
        const size = e.payload?.size
        if (e.payload?.kind === 'CARTON' && Array.isArray(size) && size.length === 3 && size.every((v) => typeof v === 'number' && v > 0)) {
          mergeMeta(actor, { palletSize: size })
        }
      }
      // A sort lane's palletizer puts the carton on by hand.
      const by = typeof e.payload?.by === 'string' ? draft.actors[e.payload.by] : undefined
      if (by) {
        mergeMeta(by, {
          activity: `Building a pallet at ${e.fromLoc ?? 'a sort lane'}`,
          cartonsBuilt: Number(by.meta?.cartonsBuilt ?? 0) + 1,
          // Working, though standing still: the follow card's test for waiting reads it.
          handledUntil: e.ts + (e.durMs ?? 0),
        })
      }

      // The cartons are now on the pallet. Leaving them visible would count every one
      // twice — once as itself on the stand, once inside the load it is part of — and
      // they would never leave. Same lineage rule the tote follows into its carton.
      const consumed = e.payload?.consumed
      if (Array.isArray(consumed)) {
        for (const cartonId of consumed) {
          const carton = typeof cartonId === 'string' ? draft.actors[cartonId] : undefined
          if (carton) {
            carton.visible = false
            carton.move = undefined
            carton.renderPos = undefined
            carton.carriedBy = undefined
          }
        }
      }
      return
    }

    default:
      return
  }
}

export const outbound: FlowModule = {
  id: 'outbound',
  eventTypes: EVENT_TYPES,
  reduce,
}

export type { ServiceLevel }
