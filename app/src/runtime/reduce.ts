import { applyStock } from '../contracts/stock'
/**
 * The root reducer — the core of the twin.
 *
 * `fold` is pure: it never mutates the state handed to it, and the same
 * (state, events) always produces the same output. That is the property the whole
 * replay rests on — playing to t, scrubbing to t, and reversing to t must all land
 * on identical state.
 *
 * The fold clones once on entry and then lets slices mutate that private draft.
 * Cloning per event would be the literal reading of "clone the working state per
 * step", but it is O(actors) per event for no observable gain: the draft is not
 * reachable by any caller until fold returns, so the observable contract is the same
 * and replay stays fast enough to fold thousands of events per seek.
 */

import { SLICE_FOR_EVENT } from '../flows'
import type {
  Actor,
  MasterData,
  ReduceContext,
  TwinEvent,
  Vec3,
  WorldState,
} from '../contracts/replay'
import { copyShuttle, openShuttle } from '../contracts/shuttle-state'
import { headingAt, positionAt } from './motion'

/**
 * The state the window opens on: an empty world seeded with master data's opening
 * on-hand balances.
 *
 * This is the correct start for any reconstruction. `emptyWorldState` exists for tests
 * that fold a hand-written log with no master inventory; production paths (snapshots,
 * conservation check) start here so that picking pre-existing reserve stock doesn't read
 * as a negative balance.
 */
export function initialWorldState(master: MasterData, t: number): WorldState {
  const state = emptyWorldState(t)
  state.inventory = { ...master.inventory }
  if (master.shuttleStorage) {
    state.shuttleStorage = new Map(Object.entries(master.shuttleStorage).map(([id, opening]) => [id, openShuttle(opening)]))
  }
  return state
}

export function emptyWorldState(t = 0): WorldState {
  return {
    t,
    actors: {},
    equipmentStates: new Map(),
    doorOccupied: {},
    laneCounts: {},
    inventory: {},
    waves: {},
    pickDensity: {},
    zoneProductivity: {},
    totals: {
      unitsHandled: 0,
      linesPicked: 0,
      cartonsBuilt: 0,
      ordersShipped: 0,
      trucksDeparted: 0,
    },
  }
}

function cloneActor(actor: Actor): Actor {
  return {
    ...actor,
    pos: [actor.pos[0], actor.pos[1], actor.pos[2]],
    renderPos: actor.renderPos ? ([...actor.renderPos] as Vec3) : undefined,
    move: actor.move
      ? {
          from: [actor.move.from[0], actor.move.from[1], actor.move.from[2]],
          to: [actor.move.to[0], actor.move.to[1], actor.move.to[2]],
          startTs: actor.move.startTs,
          endTs: actor.move.endTs,
          // The path polyline comes from the immutable event log and is never
          // mutated by a slice, so it is shared rather than copied. Copying it
          // per actor per snapshot was the single largest cost in the fold.
          path: actor.move.path,
          timeline: actor.move.timeline,
        }
      : undefined,
    meta: actor.meta ? { ...actor.meta } : undefined,
  }
}

/** Deep copy of the mutable parts of a world state. */
export function cloneWorldState(state: WorldState): WorldState {
  const actors: Record<string, Actor> = {}
  for (const id in state.actors) {
    actors[id] = cloneActor(state.actors[id])
  }

  const waves: WorldState['waves'] = {}
  for (const id in state.waves) {
    const w = state.waves[id]
    waves[id] = {
      ...w,
      byService: {
        EXPRESS: { ...w.byService.EXPRESS },
        STANDARD: { ...w.byService.STANDARD },
        ECONOMY: { ...w.byService.ECONOMY },
      },
    }
  }

  const zoneProductivity: WorldState['zoneProductivity'] = {}
  for (const zone in state.zoneProductivity) {
    zoneProductivity[zone] = { ...state.zoneProductivity[zone] }
  }

  return {
    t: state.t,
    actors,
    equipmentStates: new Map(state.equipmentStates),
    ...(state.shuttleStorage && {
      shuttleStorage: new Map(Array.from(state.shuttleStorage, ([id, storage]) => [id, copyShuttle(storage)])),
    }),
    doorOccupied: { ...state.doorOccupied },
    laneCounts: { ...state.laneCounts },
    inventory: { ...state.inventory },
    waves,
    pickDensity: { ...state.pickDensity },
    zoneProductivity,
    totals: { ...state.totals },
  }
}

/** Build the read-only context slices consult while folding. */
export function createReduceContext(master: MasterData, events?: readonly TwinEvent[]): ReduceContext {
  // Each event's link to the same actor's next one, so an imported operator between two
  // closely spaced tasks is known to be coming back rather than gone.
  let nextEventTs: Map<string, number> | undefined
  if (events) {
    nextEventTs = new Map()
    const previous = new Map<string, string>()
    for (const e of events) {
      if (!e.actorId) continue
      const before = previous.get(e.actorId)
      if (before) nextEventTs.set(before, e.ts)
      previous.set(e.actorId, e.id)
    }
  }
  return {
    master,
    nextEventTs,
    posOf(locId: string): Vec3 {
      const loc = master.locations[locId]
      if (!loc) {
        // Unreachable for a validated dataset; loud rather than silently at origin.
        throw new Error(`Unknown location id in event log: ${locId}`)
      }
      return loc.pos
    },
  }
}

/**
 * Apply one event to a draft. Exported so the incremental playhead and the
 * snapshot fold share exactly one code path for "what does an event do" —
 * the two reconstruction paths differ only in where they start, which is what
 * makes the dual-path equivalence test meaningful.
 */
export function applyEvent(draft: WorldState, e: TwinEvent, ctx: ReduceContext): void {
  const slice = SLICE_FOR_EVENT.get(e.type)
  if (!slice) {
    throw new Error(`No flow owns event type "${e.type}" (event ${e.id})`)
  }
  applyStock(draft.inventory, e)
  slice(draft, e, ctx)
  draft.t = e.ts
}

/** Pure fold: returns new state, leaves `state` untouched. */
export function fold(
  state: WorldState,
  events: readonly TwinEvent[],
  ctx: ReduceContext,
  t?: number,
): WorldState {
  const draft = cloneWorldState(state)
  for (let i = 0; i < events.length; i += 1) {
    applyEvent(draft, events[i], ctx)
  }
  if (t !== undefined) draft.t = t
  return draft
}

/**
 * Resolve every actor's sub-event position for time `t`.
 *
 * Interpolation is deliberately separate from the fold: the fold decides *what is
 * true* at the last event, interpolation decides *where things are* between events.
 * Keeping them apart is why the fold can be compared for equality across paths.
 */
export function interpolate(state: WorldState, t: number): WorldState {
  for (const id in state.actors) {
    const actor = state.actors[id]
    if (actor.handoffPose) delete actor.handoffPose

    // Actors that leave the site retire on a timestamp, so scrubbing back brings them
    // back — visibility stays a function of t, not of playback history.
    if (actor.visibleUntil !== undefined) {
      actor.visible = t < actor.visibleUntil
    }

    const move = actor.move
    if (!move) {
      actor.renderPos = undefined
      continue
    }

    if (t >= move.endTs) {
      // The move is done; the fold already settled `pos` at the destination.
      actor.renderPos = undefined
      const heading = headingAt(move, move.endTs)
      if (heading !== undefined) actor.heading = heading
      continue
    }

    actor.renderPos = positionAt(move, t)
    const heading = headingAt(move, t)
    if (heading !== undefined) actor.heading = heading
  }
  state.t = t
  return state
}

/** Where to draw an actor: its in-flight position if it has one, else where it settled. */
export function displayPos(actor: Actor): Vec3 {
  return actor.renderPos ?? actor.pos
}
