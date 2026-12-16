/**
 * Digital Twin — the data contract.
 *
 * This file is the single definition of what the twin consumes. The Python generator
 * mirrors it (generator/events.py holds the event-type constants; generator/writer.py
 * emits these shapes) and nothing else is shared between the two sides — rewrite the
 * generator in any language and only this contract has to hold.
 *
 * Pure types only: no React, no three, no DOM. `runtime/` must stay runnable in a test
 * or a plain Node script, because the fold is the part that has to be provably correct.
 */

import type { Grounding } from './provenance'
import type { EquipmentObservation, EquipmentState } from './equipment.ts'
import type { ShuttleOpening, ShuttleState } from './shuttle-state.ts'

export type Vec3 = [number, number, number]

export type ServiceLevel = 'EXPRESS' | 'STANDARD' | 'ECONOMY'
export const SERVICE_LEVELS: readonly ServiceLevel[] = ['EXPRESS', 'STANDARD', 'ECONOMY']

export const SYSTEMS = ['WMS', 'OMS', 'TMS', 'YMS', 'WCS', 'FMS'] as const
export type System = (typeof SYSTEMS)[number]

/** Storage type drives which pick flow and which equipment apply. */
export type LocationType =
  | 'DOCK_IN'
  | 'DOCK_OUT'
  | 'RECEIVING'
  | 'BULK_RESERVE'
  | 'RACK_RESERVE'
  | 'CASE_PICK'
  | 'EACH_PICK'
  | 'PACK'
  | 'GTP_STATION'
  | 'PACK_INDUCT'
  | 'PACK_BUILD'
  | 'STAGE'
  | 'STAGE_STAND'
  | 'YARD_SLOT'
  | 'GATE'
  | 'CHARGE'
  /**
   * A robot pick module: where a person stands to pick into a robot at a bay, a
   * station where robots are unloaded and loaded and its associate's stand, and the sorter's
   * carrier pallet spots.
   */
  | 'AMR_PICK_STAND'
  | 'AMR_STATION'
  | 'AMR_STATION_STAND'
  | 'AMR_QUEUE'
  | 'SORT_STAND'
  | 'SORT_PALLET'

export interface Location {
  id: string
  type: LocationType
  zone: string
  pos: Vec3
  /** Rack level (0 = floor). Gates which equipment can serve the location. */
  level?: number
  /** BULK_RESERVE only: max pallets high, from the SKU's stackHeight. */
  stackMax?: number
  /** Storage aisle index, when the location sits in one. Used for rack rendering. */
  aisle?: number
}

export interface Sku {
  id: string
  name: string
  dims: Vec3
  weight: number
  velocity: 'A' | 'B' | 'C'
  unitsPerCase: number
  casesPerPallet: number
  stackHeight: number
  pickUnit: 'EACH' | 'CASE' | 'PALLET'
  /**
   * The network family this item rolls up into, so a site-day can be summarized per family
   * for the level above. Absent on bundles whose source states none.
   */
  family?: string
}

export interface Carrier {
  id: string
  name: string
  /** Short code stencilled on the trailer side in the scene. */
  code: string
}

/** Equipment differs by vertical reach — the clearest visual tell in the scene. */
export type EquipmentType =
  | 'FORKLIFT'
  | 'PALLET_JACK'
  | 'REACH_TRUCK'
  | 'DOUBLE_FORKLIFT'
  | 'ORDER_PICKER'
  | 'AMR'
  | 'PICK_CART'

export type WorkerRole =
  | 'PICKER'
  | 'PUTAWAY'
  | 'REPLEN'
  | 'PACKER'
  | 'RECEIVER'
  | 'SHIPPER'
  | 'LOADER'
  /** Collaborative picking: the robot, the person picking into it, and the person at a station unloading and loading it. */
  | 'ROBOT'
  | 'ZONE_PICKER'
  | 'INDUCTOR'
  | 'PALLETIZER'
  | 'CART_PICKER'
  | 'GTP_PICKER'
  | 'DECANTER'

export interface ResourceDef {
  id: string
  role: WorkerRole
  equipment?: EquipmentType
  homeZone: string
  /** Highest rack level this equipment can reach. */
  maxLevel?: number
}

export interface Facility {
  id: string
  name: string
  size: Vec3
  zones: string[]
}

export interface OrderRecord {
  id: string
  service: ServiceLevel
  shipBy: number
  lines: OrderLine[]
}

export interface OrderLine {
  id: string
  sku: string
  qty: number
  pickType: PickType
}

export interface LoadRecord {
  id: string
  carrier: string
  doorId: string
  cutoff: number
  orderIds: string[]
}

export interface TrailerRecord {
  id: string
  carrier: string
  direction: 'IN' | 'OUT'
  appointment: number
  /** Outbound trailers carry a load; inbound trailers carry an ASN. */
  loadId?: string
  asnId?: string
}

/**
 * One row of on-hand detail beside the opening count. Rows for a location and SKU add up to
 * that key's `inventory` count. Lot, status, container and expiry are carried as supplied;
 * replay balances read only the counts.
 */
export interface InventoryDetailRow {
  location: string
  sku: string
  qty: number
  lot?: string
  status?: string
  lpn?: string
  expiry?: string
  [key: string]: unknown
}

/** One line of an advance ship notice. Quantities are whole counts in the item's lowest pickable unit. */
export interface AsnLine {
  sku: string
  pallets?: number
  unitsPerPallet?: number
  /** Expected units on the line. */
  qty?: number
  /** `PALLET`: whole pallets. `CASE`: one lot of `unitsPerPallet` units in whole cases. */
  kind?: string
  [key: string]: unknown
}

/** An advance ship notice: what an inbound trailer is expected to bring. Carried, not modeled. */
export interface AsnRecord {
  id?: string
  trailerId?: string
  appointment?: number
  doorId?: string
  lines: AsnLine[]
  [key: string]: unknown
}

/** A scheduled store-route departure, as the generator writes it on a day with store routes. */
export interface TruckRecord {
  id: string
  route: string
  carrier: string
  departs: number
  spotAt?: number
  stagedBy?: number
  orderIds: string[]
  trailerId?: string | null
  loadId?: string | null
}

/**
 * Item, order and location records keep attributes the replay does not read. The fields
 * declared above are the ones with a defined meaning; see docs/data-contract.md.
 */
export interface MasterData {
  facility: Facility
  locations: Record<string, Location>
  skus: Record<string, Sku>
  /** Optional. Older bundles and imports can omit carrier names. */
  carriers?: Record<string, Carrier>
  resources: Record<string, ResourceDef>
  orders: Record<string, OrderRecord>
  loads: Record<string, LoadRecord>
  trailers: Record<string, TrailerRecord>
  /**
   * Opening on-hand at the window start, keyed `${locId}|${sku}`.
   *
   * The event log records *changes*, so without an opening balance the first pick from
   * pre-existing reserve stock would drive `WorldState.inventory` negative and trip the
   * twin's own conservation check. This is the balance the fold starts from; every later
   * value is that balance plus the events applied so far.
   */
  inventory: Record<string, number>
  /** Optional lot, status, container and expiry detail behind the `inventory` counts. */
  inventoryDetail?: InventoryDetailRow[]
  /** Optional advance ship notices keyed by ASN ID. */
  asns?: Record<string, AsnRecord>
  /** Optional store-route departure schedule keyed by truck ID. */
  trucks?: Record<string, TruckRecord>
  shuttleStorage?: Record<string, ShuttleOpening>
}

export type PickType = 'EACH' | 'CASE' | 'PALLET'

/**
 * The labour ledger's task vocabulary. Mirrors `LEDGER_TASK_TYPES` in the generator, and
 * is the granularity a customer's WMS labour export arrives at.
 *
 * `COUNT` is declared and not yet produced: cycle counting is real warehouse labour this
 * model does not simulate. Everything else is emitted, and every role on the roster books
 * against one of them — a role with no task type is a role whose day the ledger cannot
 * explain.
 */
export const HANDLING_TYPES = [
  'PICK', 'PUTAWAY', 'PACK', 'REPLEN', 'UNLOAD', 'LOAD', 'STAGE', 'COUNT',
  'MISSION', 'INDUCT', 'DROPOFF', 'BUILD', 'DECANT', 'CARTON_OPEN', 'CARTON_CLOSE',
] as const
export type HandlingType = (typeof HANDLING_TYPES)[number]

/**
 * WMS handling ledger — one row per completed handling action. A derived view of the
 * event chain, shipped as a file so the inspector and KPIs read the same numbers the
 * animation does. `travelMs` / `handleMs` is the split routing strategy moves.
 */
export interface HandlingTask {
  id: string
  type: HandlingType
  status: 'DONE' | 'SHORT' | 'EXCEPTION'
  operatorId: string
  equipmentId?: string
  waveId?: string
  sku: string
  qty: number
  orderLineId?: string
  lpn?: string
  fromLoc: string
  toLoc: string
  zone: string
  assignedTs: number
  startTs: number
  endTs: number
  travelMs: number
  handleMs: number
  /**
   * The events this row summarises. A view that can say what it is a view of can be
   * checked against the log exactly, rather than through a guessed join key — and it is
   * the map an ingested task log needs in reverse, to know which events its rows produce.
   */
  eventIds: string[]
  pickType?: PickType
  exception?: 'SHORT_PICK' | 'DAMAGE' | 'NOT_FOUND'
}

// ---------------------------------------------------------------------------
// Findings — problems the bundle carries with it
// ---------------------------------------------------------------------------

export type FindingKind =
  // Operations — folded from the event log. What the building did.
  | 'face-congestion'
  | 'pack-dwell'
  | 'staging-dwell'
  | 'aisle-imbalance'
  | 'door-wait'
  | 'labour-wait'
  // Realism — swept from the replayed geometry. How the building looks doing it.
  | 'collision'
  | 'turning'
  | 'idle-in-aisle'
  | 'in-furniture'

/**
 * A problem, in a form a camera and a clock can act on.
 *
 * Lives here rather than beside the detectors because it is *bundle data*: the fidelity
 * harness writes findings into `meta.findings`, so the shape is part of the contract an
 * adapter has to satisfy. It was reached through a cast at the one place that reads it,
 * which is exactly how `FindingKind` came to be two kinds out of date while the harness
 * emitted them and the compiler saw nothing.
 */
export interface Finding {
  id: string
  /** One line, in the operator's language. Shown as the tour caption. */
  headline: string
  kind: FindingKind
  /** Where the camera should look. World metres, (x, z). */
  position: [number, number]
  /** Zone id, for grouping and for the overlay to scope itself. */
  zone: string
  /** The span the clock should seek into, so the viewer sees it happening. */
  window: [number, number]
  /** Legacy wire name for a measure. Compare only within the same metric and unit. */
  cost: { metric: string; value: number; unit: string }
  /** Event ids behind the claim, so it can be clicked through to the log. */
  evidence: string[]
}

// ---------------------------------------------------------------------------
// The event log — the timeline
// ---------------------------------------------------------------------------

export const EVENT_TYPES = [
  'TRUCK_ARRIVE_GATE', 'DOCK_ASSIGN', 'TRUCK_DOCK', 'UNLOAD_START',
  'UNLOAD_END', 'RECEIPT_SCAN', 'PUTAWAY_ASSIGN', 'PUTAWAY_MOVE',
  'PUTAWAY_CONFIRM', 'REPLEN_ASSIGN', 'REPLEN_MOVE', 'REPLEN_CONFIRM',
  'WAVE_RELEASE', 'PICK_ASSIGN', 'PICK_MOVE', 'PICK_CONFIRM',
  'TOTE_TO_PACK', 'PACK_START', 'CARTONIZE', 'PACK_COMPLETE',
  'PALLETIZE', 'CONVEY', 'SORT_DIVERT', 'LOAD_START', 'LOAD_SCAN',
  'SHIP_CONFIRM', 'DISRUPTION', 'TRUCK_DEPART', 'EQUIPMENT_PARK', 'EQUIPMENT_STATE',
  'AMR_MOVE', 'AMR_STATE', 'AMR_INDUCT', 'AMR_DROPOFF',
  'ASRS_MOVE', 'GTP_OPEN', 'ASRS_DECANT', 'ASRS_STAFF',
  'CART_SETUP', 'CART_DROPOFF',
] as const
export type EventType = (typeof EVENT_TYPES)[number]

export interface EventRefs {
  componentId?: string
  orderId?: string
  taskId?: string
  loadId?: string
  waveId?: string
  sku?: string
  lpn?: string
  trailerId?: string
  laneId?: string
  orderLineId?: string
  asnId?: string
}

export interface TwinEvent {
  /** Stable and sortable; ties in `ts` break by `id`. */
  id: string
  /** Epoch ms, sim time. */
  ts: number
  system: System
  type: EventType
  /** Resource/truck performing the event — decides which actor moves. */
  actorId?: string
  refs: EventRefs
  fromLoc?: string
  toLoc?: string
  /** Planned duration of the motion; the interpolation window. */
  durMs?: number
  payload?: EventPayload
}

/**
 * Event payload. Deliberately a named shape rather than `Record<string, unknown>`:
 * the reducers read these fields, so they belong in the contract where the generator
 * can be held to them.
 */
export interface EventPayload {
  qty?: number
  inventoryFrom?: string
  part?: boolean
  pickType?: PickType
  service?: ServiceLevel
  /** Generator-computed shortest path on the aisle graph, baked in. */
  path?: Vec3[]
  /**
   * Milliseconds from `ts` at each `path` vertex. A wait uses two vertices at the same
   * position. Without a timeline, motion proceeds uniformly along the path.
   */
  timeline?: number[]
  status?: string
  exception?: string
  /** WAVE_RELEASE: planned line count, and the per-service split. */
  plannedLines?: number
  plannedByService?: Partial<Record<ServiceLevel, number>>
  /** Actor presentation hints. */
  kind?: ActorKind
  equipment?: EquipmentType
  equipmentState?: EquipmentState
  reason?: string
  carrier?: string
  doorId?: string
  /** Cartonization output. */
  cartonId?: string
  cartonDims?: Vec3
  /** Sortation. */
  laneId?: string
  /**
   * Why a picker stood still at this stop, split by cause because the causes have
   * different fixes. `queueMs` is another worker on the face — congestion. `waitMs` is no
   * stock on the face yet — a replenishment that had not landed, which is a wave-release
   * problem and not a congestion one at all.
   *
   * Both per stop, never cumulative across a tour: a running total reported on every
   * confirm is summed n times by anything that folds the log, which is exactly how batch
   * picking once showed a 65x congestion rise that was entirely an artefact.
   *
   * Declared here rather than reached through `as number` at each reader — which is what
   * `queueMs` was doing, in the interface whose own docstring says the reducers' fields
   * belong in the contract.
   */
  queueMs?: number
  waitMs?: number
  /** Travel and touch time a confirm reports for its own task. */
  travelMs?: number
  handleMs?: number
  /** Free-form extras stay possible without weakening the fields above. */
  [key: string]: unknown
}

export function completesPickLine(event: TwinEvent): boolean {
  return event.type === 'PICK_CONFIRM' && event.payload?.part !== true
}

// ---------------------------------------------------------------------------
// World state — what the fold produces
// ---------------------------------------------------------------------------

export type ActorKind =
  | 'WORKER'
  | 'PICK_CART'
  | 'FORKLIFT'
  | 'PALLET_JACK'
  | 'REACH_TRUCK'
  | 'DOUBLE_FORKLIFT'
  | 'ORDER_PICKER'
  | 'TOTE'
  | 'CASE'
  | 'CARTON'
  | 'PALLET'
  | 'TRUCK'
  | 'AMR'

/**
 * What a collaborative robot is doing, for its status light and tablet. The
 * generator states it on the robot's events; the scene only colours it.
 */
export type AmrState =
  | 'idle'
  | 'travel'
  | 'wait'
  | 'serve'
  | 'induct'
  | 'unload'
  | 'charge'
  | 'blocked'
  | 'exception'

/** Which container carrier a robot wears: one container on a tray, or two levels of two. */
export type RobotTop = 'tray' | 'array'

export interface MoveSegment {
  conveyor?: boolean
  from: Vec3
  to: Vec3
  startTs: number
  endTs: number
  /** Waypoint polyline from the event; absent means a straight segment. */
  path?: Vec3[]
  /**
   * Milliseconds from `startTs` at which the actor is at each `path` vertex, when the
   * producer planned its timing — a wait is two vertices at one place. Absent means the path
   * is walked at one speed, which is the only reading a bare task log supports.
   */
  timeline?: number[]
}

export interface Actor {
  id: string
  kind: ActorKind
  visible: boolean
  /**
   * Settled position: where the fold says this actor is as of the last applied event.
   * Owned exclusively by the reducers — interpolation must never write here, or the two
   * reconstruction paths stop agreeing (see `renderPos`).
   */
  pos: Vec3
  /**
   * Interpolated position for the current `t`, when a move is in flight.
   *
   * Kept separate from `pos` on purpose. Interpolation is a *view* of the fold, not part
   * of it: if it wrote back into `pos`, a later event that resolves an actor's position
   * from state would read a half-finished move on the incremental path and a settled
   * value on the snapshot path, and `worldStateAt(t)` would stop being a pure function
   * of (snapshot, events, t).
   */
  renderPos?: Vec3
  /** Facing angle in radians about Y, derived from the active move. */
  heading?: number
  /** Render-only pose during an explicitly modeled transfer. */
  handoffPose?: { yaw: number; reach: number; stride: number }
  /**
   * Absolute time after which this actor is no longer on site.
   *
   * Some actors leave rather than stop — a departing trailer drives to the gate and is
   * gone. Expressing that as a time rather than a flag keeps it a pure function of `t`:
   * scrub back before it and the trailer is present again.
   */
  visibleUntil?: number
  /** End of the latest task-derived observation window; used by imported active-work views. */
  observedUntil?: number
  service?: ServiceLevel
  move?: MoveSegment
  /** Mast/fork target level, for equipment that lifts. */
  lift?: number
  /**
   * The hoist as data: the mast rises over `liftHoistMs` starting at `liftRiseAt`
   * (arrival at the bay), holds, and descends over the same span ending at `liftDownAt`
   * plus the hoist. Height is a pure function of t from these — the last piece of motion
   * that used to be a client-side smoother, which meant scrubbing settled instead of
   * being exact.
   */
  liftRiseAt?: number
  liftHoistMs?: number
  liftDownAt?: number
  /**
   * True while the actor is travelling backwards.
   *
   * Facing and direction of travel are different things. A trailer reverses onto a dock —
   * rear doors first, cab pointing out — and then drives *forward* off it without turning
   * round. Deriving facing from the direction of travel alone makes the trailer swing
   * through 180 degrees as it pulls away, which puts it briefly inside the building.
   */
  reversing?: boolean
  /** Whether the actor is currently carrying a unit load, for rendering. */
  carrying?: boolean
  /**
   * Freight only: the actor this unit load is riding on.
   *
   * A tote exists from its first pick, but it has no motion of its own until the picker
   * hands it off — it rides the machine. Rendering resolves a carried actor's position
   * from its carrier every frame, and `applyMotion` clears the link the moment the actor
   * gets a movement of its own, so a unit load is never in two motion regimes at once.
   */
  carriedBy?: string
  /**
   * Freight only: this unit's place in the stack on whatever is carrying it.
   *
   * A case picked into a pallet has no position of its own once it is aboard — it has a
   * slot, and the slot is resolved against the carrier every frame. That is what stops a
   * built pallet's contents from drifting apart as the machine moves.
   */
  carriedSlot?: number
  /** Robots only: what the robot is doing now, which its status light shows. */
  amrState?: AmrState
  /**
   * Robots only: when a timed state (served, loaded, unloaded) ends. Past it the robot is
   * waiting, and a finished move reads the same way: `robotStateAt` is a pure function of t.
   */
  amrStateUntil?: number
  meta?: ActorMeta
}

export interface ActorMeta {
  role?: WorkerRole
  equipment?: EquipmentType
  orderId?: string
  waveId?: string
  taskId?: string
  loadId?: string
  trailerId?: string
  carrier?: string
  sku?: string
  lpn?: string
  laneId?: string
  doorId?: string
  zone?: string
  /** Robots only: the container carrier its fleet profile fits. */
  robotTop?: RobotTop
  /** Human-readable line describing what the actor is doing right now. */
  activity?: string
  [key: string]: unknown
}

export interface WaveStat {
  id: string
  releasedAt: number
  planned: number
  picked: number
  packed: number
  ready: number
  shipped: number
  byService: Record<ServiceLevel, { planned: number; done: number }>
}

export interface ZoneProductivity {
  /** Units handled in this zone up to `t`. */
  units: number
  /** Completed handling actions in this zone up to `t`. */
  actions: number
  travelMs: number
  handleMs: number
}

export interface WorldState {
  t: number
  actors: Record<string, Actor>
  equipmentStates: Map<string, EquipmentObservation>
  shuttleStorage?: Map<string, ShuttleState>
  /** doorId -> trailerId */
  doorOccupied: Record<string, string | null>
  /** laneId -> carton count */
  laneCounts: Record<string, number>
  /** `${locId}|${sku}` -> qty */
  inventory: Record<string, number>
  waves: Record<string, WaveStat>
  /** Pick activity per location, for the density heatmap. */
  pickDensity: Record<string, number>
  /** Rolling productivity per zone, folded from the same events as the animation. */
  zoneProductivity: Record<string, ZoneProductivity>
  /**
   * What has gone wrong today, folded from the log like everything else — so scrubbing
   * backwards clears it rather than leaving a stale band on the timeline.
   */
  disruptions?: {
    id: string
    kind: string
    target: string
    startMs: number
    endMs: number
    description: string
  }[]
  /** Cumulative counters for the KPI readout. */
  totals: {
    unitsHandled: number
    linesPicked: number
    cartonsBuilt: number
    ordersShipped: number
    trucksDeparted: number
  }
}

export interface SimulationParams {
  speeds: {
    walk: number
    forklift: number
    orderPicker: number
    truck: number
    yardManoeuvre: number
    yardRoad: number
    conveyor: number
  }
  mast: {
    levelHeightM: number
    hoistSpeedMps: number
  }
}

export interface DatasetMeta {
  /** Synthetic generator seed; absent for imported operational datasets. */
  seed?: number
  windowStart: number
  windowEnd: number
  /** The 3-4h surge window the camera and scrubber default to. */
  focusStart: number
  focusEnd: number
  tickMs: number
  generatedAt: string
  version: string
  /** How master/events/handling are encoded on disk. `meta.json` is always plain. */
  encoding: 'gzip' | 'identity'
  /** Fingerprint of the layout carried by the bundle. */
  layoutHash: string
  /**
   * The building as data: dimensions *and* travel topology.
   *
   * Was reached through casts at three call sites before this — the bundle has carried it
   * since layout moved into the data, and the contract in docs/data-contract.md specifies
   * it, so the type has no business pretending otherwise.
   */
  layout?: LayoutMeta
  /** Routing strategy the bundle was generated with, for the baseline-vs-optimized beat. */
  /** Synthetic routing policy; absent when source movement was reconstructed. */
  routingStrategy?: string
  facilityId: string
  source?: {
    kind: 'synthetic' | 'imported'
    adapter?: string
    adapterVersion?: string
    datasetId: string
    label: string
    timezone?: string
    /** Content fingerprint of the adapter/compiler inputs that produced this bundle. */
    compilerId?: string
    /** Deterministic source + window + compiler identity for this exact compilation. */
    runId?: string
  }
  quality?: {
    status: 'usable' | 'degraded'
    summary: string
    issueCount: number
    report?: string
    highlights?: {
      code: string
      label: string
      value: string
    }[]
  }
  runtime?: {
    /** Desired upper bound for full-state checkpoints held in browser memory. */
    snapshotTarget?: number
  }
  /** Evidence-backed UI capabilities shared by the viewer and agent actions. */
  presentation?: {
    schemaVersion: string
    features: {
      waveLifecycle: { supported: boolean; reason?: string | null; evidence?: Record<string, unknown> }
      focusWindow: {
        supported: boolean
        label?: string
        start?: number
        end?: number
        reason?: string
        evidence?: Record<string, unknown>
      }
      physicalMotion: {
        supported: boolean
        classification: string
        reason?: string
      }
      /** Whether operators are known continuously or only while a task records them. */
      operatorPresence?: { basis: 'continuous' | 'task-observed' }
      analysisOverlays?: Record<'density' | 'traffic' | 'congestion', {
        supported: boolean
        classification: string
        reason?: string | null
        evidence?: Record<string, unknown>
      }>
    }
    views: { count: number; source: string }
  }
  /**
   * The physics the generator timed the day with — carried in the bundle so the renderer
   * shares them as data rather than mirrored constants. A bundle generated with a
   * different corner model or hoist speed replays correctly with no app change; this is
   * the pattern every remaining mirrored constant migrates through.
   */
  params: SimulationParams
  /**
   * Problems the harness precomputed by sweeping the replayed geometry.
   *
   * Declared rather than reached through a cast at the call site. The cast is why
   * `FindingKind` sat two kinds out of date — `idle-in-aisle` and `in-furniture` were
   * being written here and read back the whole time, and nothing could see it.
   */
  findings?: Finding[]
  /** Full effective generator configuration, for provenance. Opaque to the app. */
  config?: unknown
  /**
   * What this run is: its name, the world it faced, the policy it ran under, and anything
   * that went wrong. `world` is the comparability contract — two bundles may only be
   * compared if their worlds are identical, because a counterfactual whose two sides
   * faced different days is not a counterfactual.
   */
  scenario?: ScenarioMeta
  counts: {
    events: number
    orders: number
    orderLines: number
    handlingTasks: number
    skus: number
    locations: number
  }
  /**
   * Where each aspect of the bundle came from, in the four words of `contracts/provenance.ts`.
   * Older bundles may omit grounding. The loader validates it when present.
   */
  grounding?: Grounding
  /**
   * What a generated day records beside the replay: the day it was given, its roster, the
   * labor standards it was planned with and its stock check. A bundle without them is valid
   * and replays the same way. See docs/data-contract.md.
   */
  orderBook?: OrderBookMeta
  shifts?: ShiftRosterMeta
  /** Labor standards the day was planned with. Their shape belongs to the producer. */
  standards?: Record<string, unknown>
  standardsFile?: StandardsFileMeta
  /** Stock at the close against the open, in units, keyed by the producer's stock class. */
  stockCheck?: Record<string, StockCheckMeta>
}

/** What identifies the day's orders. Two bundles with the same digest faced the same day. */
export interface OrderBookMeta {
  /** The producer's fingerprint of the items, orders, carriers and stock the day was given. */
  digest: string
  kind?: string
  orders?: number
  lines?: number
  units?: number
  routes?: number
  trucks?: number
  stores?: number
  [key: string]: unknown
}

/** One break or lunch in a person's shift. `start` and `end` are present once it was taken. */
export interface ShiftGapMeta {
  paid: boolean
  kind?: string
  /** Epoch ms the gap was planned for. */
  scheduled?: number
  minutes?: number
  start?: number
  end?: number
}

/** One person on the roster. The role is free text: a producer names its own jobs. */
export interface ShiftPersonMeta {
  role: string
  shift: string
  /** Epoch ms. */
  start: number
  end: number
  staysOn?: boolean
  gaps?: ShiftGapMeta[]
}

export interface ShiftRosterMeta {
  /** Everyone on the day's roster, keyed by the operator ID the handling records use. */
  people: Record<string, ShiftPersonMeta>
  /** Each shift's hours by name, in epoch ms. */
  shifts?: Record<string, { start: number; end: number }>
  /** People planned for each shift, under the producer's own crew names. */
  crew?: Record<string, Record<string, number>>
  /** Whether an idle person may take another role's waiting work. */
  moves?: boolean
}

/** The labor standards file a generated day named. Never where the file was read from. */
export interface StandardsFileMeta {
  name: string
  /** First 16 hexadecimal characters of the SHA-256 of the file's values. */
  digest: string
  /** The `policy.times` fields the generator computed from the file's element times. */
  derived: string[]
}

export interface StockCheckMeta {
  open: number
  received: number
  picked: number
  close: number
  /** Closing units by kind of location. */
  at?: Record<string, number>
}

/** Everything the runtime needs, once loaded. */
/** A disruption the generator was told to apply. Minutes are from the window start. */
export interface DisruptionMeta {
  kind: 'door_out' | 'worker_absent' | 'equipment_down' | 'trailer_late'
  target: string
  start_minutes: number
  duration_minutes: number
  delay_minutes: number
}

export interface ScenarioMeta {
  name: string
  /** A variant built under a manifest names the baseline it varies: that site-day's content hash. */
  parent?: string
  /** The day the building was given. Compared for equality, never merged. */
  world: Record<string, unknown>
  /** Every decision the operation made. This is what a comparison is *about*. */
  policy: Record<string, unknown>
  disruptions: DisruptionMeta[]
}

/** One axis-aligned corridor. `axis: 'x'` runs east-west at a fixed z. */
export interface GraphSegment {
  axis: 'x' | 'z'
  fixed: number
  lo: number
  hi: number
}

/**
 * The layout the bundle was generated for.
 *
 * Deliberately loose beyond the graph: `config/layout.ts` reads fields defensively and falls
 * back to defaults, which is what lets a differently shaped building load without the app
 * knowing its shape in advance.
 */
/** Where a layout came from. `site-map` is a supplied map whose own origin is unstated. */
export interface LayoutSource {
  kind: 'survey' | 'cad' | 'drawing' | 'site-map' | 'address-inference' | 'synthetic'
  /** A proposal is not the building as it stands. */
  status: 'installed' | 'proposed'
  reference?: string
  /** Locations this source placed, of all the bundle's locations. */
  coverage?: { locations: number; total: number }
}

export interface LayoutMeta extends Record<string, unknown> {
  /** `inferred` is schematic; `site-map` was compiled with a physical-map override. */
  mode?: 'inferred' | 'site-map'
  /** What the geometry is. Read this, not `mode`, to describe the building. */
  source?: LayoutSource
  /** How much of a site-map layout is declared rather than inferred. */
  grounding?: {
    status: 'none' | 'partial' | 'complete'
    exactLocationCoverage: number
    zoneAnchors: number
    declaredCorridors: boolean
  }
  graph?: GraphSegment[]
  views?: {
    id: string
    label: string
    position: Vec3
    target: Vec3
    evidence?: Record<string, unknown>
  }[]
  revision?: number
}

export interface Dataset {
  meta: DatasetMeta
  master: MasterData
  events: TwinEvent[]
  handling: HandlingTask[]
}

// ---------------------------------------------------------------------------
// Composition seams
// ---------------------------------------------------------------------------

/**
 * The only way data enters the runtime. The static bundle loader is the first adapter;
 * a live feed would be a second one, with no runtime changes.
 */
export interface DatasetSource {
  meta(): Promise<DatasetMeta>
  master(): Promise<MasterData>
  events(): Promise<TwinEvent[]>
  handling(): Promise<HandlingTask[]>
}

/** A reducer slice mutates the fold's working draft; it must stay pure w.r.t. its inputs. */
export type ReducerSlice = (draft: WorldState, e: TwinEvent, ctx: ReduceContext) => void

/** Read-only context a slice may consult while folding. */
export interface ReduceContext {
  master: MasterData
  /** Resolve a location id to a world position; throws on unknown ids (no silent skips). */
  posOf(locId: string): Vec3
  /** When the same actor's next event starts after event `id`, if the log was supplied. */
  nextEventTs?: Map<string, number>
}

/**
 * A flow is a self-contained module: the events it owns, its reducer slice, and its
 * animation mapping. Adding a flow is additive — register it in FLOWS and neither the
 * runtime nor the scene changes.
 */
export interface FlowModule {
  id: FlowId
  eventTypes: readonly EventType[]
  reduce: ReducerSlice
}

export type FlowId = 'inbound' | 'outbound' | 'yard' | 'replen' | 'equipment' | 'disruption' | 'amr' | 'sorter' | 'shuttle-storage' | 'cart'
