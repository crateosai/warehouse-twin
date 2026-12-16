/**
 * Helpers shared by the flow modules.
 *
 * These are the operations more than one flow needs (spawn an actor, attach a move,
 * move inventory, credit the handling ledger). They live here rather than in the root
 * reducer so that adding a flow stays additive and no flow imports another.
 */

import { IMPORTED_OPERATOR_GAP_BRIDGE_MS, IMPORTED_OPERATOR_IDLE_GRACE_MS } from '../contracts/observation-window'
import type {
  Actor,
  ActorKind,
  ReduceContext,
  ServiceLevel,
  TwinEvent,
  Vec3,
  WorldState,
  ZoneProductivity,
} from '../contracts/replay'

/**
 * Derive an actor's visual kind. The generator states it in `payload.kind`; when it
 * doesn't, we derive from master data (a resource's equipment, or a trailer ⇒ TRUCK).
 * Derivation from the contract is not a fallback — an actor that can be resolved by
 * neither route is a dataset defect and is rejected by `validateDataset` at load.
 */
export function actorKind(e: TwinEvent, ctx: ReduceContext, actorId: string): ActorKind {
  const stated = e.payload?.kind
  if (stated) return stated

  const resource = ctx.master.resources[actorId]
  if (resource) return resource.equipment ?? 'WORKER'

  if (ctx.master.trailers[actorId]) return 'TRUCK'
  return 'WORKER'
}

/** Get an actor, creating it at `pos` on first sight. */
export function ensureActor(
  draft: WorldState,
  id: string,
  kind: ActorKind,
  pos: Vec3,
): Actor {
  const existing = draft.actors[id]
  if (existing) return existing
  const created: Actor = { id, kind, visible: true, pos: [...pos] as Vec3, meta: {} }
  draft.actors[id] = created
  return created
}

/** Merge fields into an actor's meta without dropping what's already there. */
export function mergeMeta(actor: Actor, patch: Record<string, unknown>): void {
  const meta = actor.meta ?? (actor.meta = {})
  for (const [key, value] of Object.entries(patch)) {
    if (value !== undefined) meta[key] = value
  }
}

/** Standard meta every event can contribute, so the inspector always has context. */
export function applyCommonMeta(actor: Actor, e: TwinEvent, ctx: ReduceContext): void {
  mergeMeta(actor, {
    orderId: e.refs.orderId,
    waveId: e.refs.waveId,
    taskId: e.refs.taskId,
    loadId: e.refs.loadId,
    trailerId: e.refs.trailerId,
    sku: e.refs.sku,
    lpn: e.refs.lpn,
    laneId: e.refs.laneId,
    carrier: e.payload?.carrier,
    doorId: e.payload?.doorId,
    equipment: e.payload?.equipment ?? ctx.master.resources[actor.id]?.equipment,
    role: ctx.master.resources[actor.id]?.role,
  })
}

/**
 * Attach the motion described by an event to its actor.
 *
 * The move window is [ts, ts + durMs] and the polyline comes from the event — the
 * frontend never invents a route. A zero/absent duration is an instant
 * reposition, which is correct for conveyor hops and same-cell corrections.
 */
/** Unit loads ride beams and decks; everything else is on the floor. */
function isFreight(kind: string): boolean {
  return kind === 'TOTE' || kind === 'CASE' || kind === 'CARTON' || kind === 'PALLET'
}

/**
 * The height an actor comes to rest at when its path ends at ``tail``.
 *
 * A machine or a person stands on the floor. Freight rests at its location's height, where a
 * pallet put away to a rack beam sits although the truck's path ran along the floor, unless the
 * path set it down higher than that: a carton on a pallet being built rests on the layer below
 * it, and a carton waiting on a gravity lane on the rollers. Taking the location's height for
 * those dropped every carton on a pallet to its deck the moment it landed, so the layers
 * collapsed into one.
 */
function restingHeight(grounded: boolean, to: Vec3, tail: Vec3): number {
  return grounded ? to[1] : Math.max(to[1], tail[1])
}

export function applyMotion(draft: WorldState, e: TwinEvent, ctx: ReduceContext): Actor | undefined {
  const actorId = e.actorId
  if (!actorId) return undefined

  const rawFrom: Vec3 = e.fromLoc ? ctx.posOf(e.fromLoc) : (draft.actors[actorId]?.pos ?? [0, 0, 0])
  const rawTo: Vec3 = e.toLoc ? ctx.posOf(e.toLoc) : rawFrom

  // A rack position's height is where the *goods* sit, not where the machine stands. A
  // reach truck putting a pallet on level three drives to the face and raises its forks;
  // it does not drive up there. Taking the location's y wholesale flew the machine, its
  // wheels and its operator four metres into the air — the flying forklift, and the mast
  // fix before this was treating a symptom. Freight keeps the height, because freight is
  // what actually ends up on the beam.
  const grounded = !isFreight(actorKind(e, ctx, actorId))
  const from: Vec3 = grounded ? [rawFrom[0], 0, rawFrom[2]] : rawFrom
  const to: Vec3 = grounded ? [rawTo[0], 0, rawTo[2]] : rawTo

  const actor = ensureActor(draft, actorId, actorKind(e, ctx, actorId), from)
  actor.kind = actorKind(e, ctx, actorId)
  actor.visible = true
  applyCommonMeta(actor, e, ctx)

  const dur = e.durMs ?? 0
  // Motion events in imported bundles are task observations, including instant
  // repositions. Preserve their evidence window even when `move` is absent so the scene
  // can retire an operator after handling instead of leaving a zero-duration actor parked
  // forever. A short gap before the same operator's next task is bridged: retiring them
  // for it made a packer between back-to-back sessions blink off and on at the bench.
  // Synthetic rendering ignores this field.
  const end = e.ts + dur
  const next = ctx.nextEventTs?.get(e.id)
  actor.observedUntil = next !== undefined && next - end <= IMPORTED_OPERATOR_GAP_BRIDGE_MS
    ? Math.max(end, next) + IMPORTED_OPERATOR_IDLE_GRACE_MS
    : end + IMPORTED_OPERATOR_IDLE_GRACE_MS
  if (dur > 0 && (e.fromLoc || e.toLoc)) {
    actor.move = {
      from,
      to,
      startTs: e.ts,
      endTs: e.ts + dur,
      path: e.payload?.path,
      timeline: e.payload?.timeline,
    }
    // Settle where the *path* ends, not at the named destination. They usually agree, but
    // a route may stand off from its location — an operator stops on the aisle line beside
    // a rack face rather than inside it — and the path is the geometric truth the actor
    // was drawn along. Settling at the location would teleport it the last metre the
    // moment the move finished. (Settling at the destination rather than the origin stays
    // essential: events are monotonic, so later events see the move already finished.)
    const baked = e.payload?.path as Vec3[] | undefined
    const tail = Array.isArray(baked) && baked.length > 0 ? baked[baked.length - 1] : undefined
    actor.pos = tail ? [tail[0], restingHeight(grounded, to, tail), tail[2]] : to
  } else {
    actor.move = undefined
    // Same rule as a timed move: the baked path is the geometric truth, so an event that
    // only *places* someone can still say exactly where, without inventing a location for
    // it. A packer stands beside their bench, not in the middle of it.
    const settled = e.payload?.path as Vec3[] | undefined
    const point = Array.isArray(settled) && settled.length > 0 ? settled[settled.length - 1] : undefined
    actor.pos = point ? [point[0], restingHeight(grounded, to, point), point[2]] : to
  }
  actor.renderPos = undefined
  // Own motion ends a ride: from here this actor's position is its path, not its carrier.
  actor.carriedBy = undefined

  if (e.payload?.service) actor.service = e.payload.service

  return actor
}

function zoneBucket(draft: WorldState, zone: string): ZoneProductivity {
  const existing = draft.zoneProductivity[zone]
  if (existing) return existing
  const created: ZoneProductivity = { units: 0, actions: 0, travelMs: 0, handleMs: 0 }
  draft.zoneProductivity[zone] = created
  return created
}

/**
 * Credit one completed handling action to its zone. Counts come from the same fold
 * as the animation, so the KPI readout and the scene show the same state.
 */
export function creditHandling(
  draft: WorldState,
  ctx: ReduceContext,
  opts: { locId?: string; units: number; travelMs?: number; handleMs?: number },
): void {
  const zone = opts.locId ? ctx.master.locations[opts.locId]?.zone : undefined
  const bucket = zoneBucket(draft, zone ?? 'UNKNOWN')
  bucket.units += opts.units
  bucket.actions += 1
  bucket.travelMs += opts.travelMs ?? 0
  bucket.handleMs += opts.handleMs ?? 0
  draft.totals.unitsHandled += opts.units
}

export function serviceOf(e: TwinEvent, ctx: ReduceContext): ServiceLevel | undefined {
  if (e.payload?.service) return e.payload.service
  const orderId = e.refs.orderId
  if (!orderId) return undefined
  return ctx.master.orders[orderId]?.service
}
