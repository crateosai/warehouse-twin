/**
 * The building a bundle describes — read from `meta.layout` and the master locations.
 *
 * `layoutOf` resolves the layout carried by each bundle. Scene and camera code receive the
 * result explicitly, so each uses the layout of the building it is rendering.
 *
 * Coordinates: right-handed, Y up, metres. The dock face runs along z = 0 from the
 * building's south-west corner; the yard is south of it, at negative z.
 */

import { isGeneratedBuilding } from './traits'
import { componentRegistry, type FacilityComponents } from '../contracts/component-registry'
import { isShuttleComponent } from '../contracts/shuttle-storage'
import { readModelPlacements, type ModelPlacement } from '../contracts/asset-library'
import type { Dataset, Location, Vec3 } from '../contracts/replay'
import { ZONES, type CameraPreset, type ZoneCode } from './facility'

export type Point2 = [number, number]

export interface Door {
  id: string
  kind: 'in' | 'out'
  x: number
  z: number
}

export interface Rect {
  x: [number, number]
  z: [number, number]
  cols: number
  rows: number
}

/**
 * One level of a storage bay. `shelf` is a pick-shelving section from `y` up to the
 * next level; `pallet` is a beamed pallet position at `y`; `floor` is a pallet standing on it.
 */
export interface BayLevel {
  kind: 'shelf' | 'pallet' | 'floor'
  y: number
  locationIds: string[]
}

export interface DeclaredBox {
  id: string
  position: Vec3
  size: Vec3
  kind?: string
  color?: string
  locationIds?: string[]
  /** Declared levels; when absent the renderer derives them from the bay's locations. */
  levels?: BayLevel[]
}

export interface SiteLayout {
  /** The profile a generated building was composed from; 'imported' for a carried one. */
  profile: string
  size: Vec3
  /** The footprint, a closed polygon: the dock face on z = 0, then round the back. */
  outline: Point2[]
  /** Schematic (inferred) layouts carry graph and extent only: nothing is drawn in detail. */
  schematic: boolean
  /** Cutaway display height; does not assert a measured building elevation. */
  envelopeHeight?: number
  doors: Door[]
  /** Declared storage bays (`meta.layout.storage.bays`; `rackRuns` in older bundles). */
  bays?: DeclaredBox[]
  fixtures?: DeclaredBox[]
  receiving?: Rect
  stage?: Rect
  pack?: { xs: number[]; positions?: Vec3[]; z: number; benchSize: Vec3; buildSize: [number, number]; queueGap: number }
  storage: {
    aisleCount: number
    x0: number
    pitch: number
    z: [number, number]
    reserveLevels: number[]
    levelHeight: number
    bayWidth: number
    bayDepth: number
    /** How far north each rack block runs; shorter where the back wall steps in. */
    blockTops: number[]
  }
  standClearance: number
  yard?: {
    z: [number, number]
    slotCount: number
    slotSpacing: number
    slotX0: number
    slotZ: number
    gate: { x: number; z: number }
    gateThroat: number
    roadZ: number
  }
  cameras: CameraPreset[]
  zoneAnchors: { code: ZoneCode; label: string; pos: Vec3 }[]
  floorCenter: Vec3
  components?: FacilityComponents
  models?: readonly ModelPlacement[]
  outbound?: OutboundLine
  /** A collaborative robot pick module, when the building has one. */
  amrModule?: AmrModule
}

/** A robot pick module's geometry as the generator lays it out (`facility._amr_layout_json`). */
export interface AmrModule {
  blocks: [number, number]
  /** Centrelines of the aisles robots and associates pick in; the others are reserve aisles. */
  pickWalkways: number[]
  /** Each section's racking, as a z extent; a section of one pick aisle is one associate's zone. */
  sections: [number, number][]
  /** Floor inside the module's blocks with no racking (the apron, the cross-aisles): x0, x1, z0, z1. */
  openings: [number, number, number, number][]
  crossAisles: number[]
  /** Aisle centreline to aisle centreline: x0, x1, z0, z1. */
  extent: [number, number, number, number]
  /** The stations' tables of cartons built ahead, x0, x1, z0, z1. */
  inductTables: [number, number, number, number][]
}

/** Shared takeaway conveyor, gravity lanes and pallet stands. */
export interface OutboundLine {
  stations: { robot: [number, number]; stand: [number, number] }[]
  /**
   * The belt's centreline as [x, z, top height]. Each run lies along x or along z, the belt turns
   * only where it runs level, and a section lower than `clearance` blocks a truck.
   */
  belt: { width: number; clearance: number; path: [number, number, number][] }
  /** Each station's queue, nearest first: where the robots due at it next wait their turn. */
  queues: [number, number][][]
  /**
   * The sort lanes, east to west from the belt's descent: one for each destination open at once,
   * then the overflow and hospital lanes. Each is gravity roller from the sorter's edge (`top`, a
   * z) down to its `end`,
   * `width` wide and falling `drop` over its run, with its palletizer's stand beyond the end and
   * the pallets they build beside it.
   */
  lanes: SortLane[]
  apronCorridor: number
}

export interface SortLane {
  x: number
  kind: 'destination' | 'overflow' | 'hospital'
  door: string | null
  top: number
  end: number
  width: number
  drop: number
  stand: [number, number]
  pallets: [number, number][]
  palletSize: [number, number]
}

function frontEndOf(value: unknown): OutboundLine | undefined {
  const f = obj(value)
  const belt = obj(f.belt)
  const triple = (p: unknown): p is [number, number, number] =>
    Array.isArray(p) && p.length === 3 && p.every((n) => typeof n === 'number')
  if (!Array.isArray(belt.path) || !Array.isArray(f.lanes) || !Array.isArray(f.stations)) return undefined
  const pairs = (v: unknown) => (Array.isArray(v) ? v.map((p) => pair(p, [0, 0])) : [])
  const kinds: SortLane['kind'][] = ['destination', 'overflow', 'hospital']
  return {
    stations: (f.stations as unknown[]).map((s) => ({ robot: pair(obj(s).robot, [0, 0]), stand: pair(obj(s).stand, [0, 0]) })),
    queues: Array.isArray(f.queues) ? (f.queues as unknown[]).map(pairs) : [],
    belt: { width: num(belt.width, 0.8), clearance: num(belt.clearance, 2.6), path: (belt.path as unknown[]).filter(triple) },
    lanes: (f.lanes as unknown[]).map((l) => {
      const o = obj(l)
      return {
        x: num(o.x, 0),
        kind: kinds.includes(o.kind as SortLane['kind']) ? (o.kind as SortLane['kind']) : 'destination',
        door: typeof o.door === 'string' ? o.door : null,
        top: num(o.top, 0),
        end: num(o.end, 0),
        width: num(o.width, 0.6),
        drop: num(o.drop, 0.15),
        stand: pair(o.stand, [0, 0]),
        pallets: pairs(o.pallets),
        palletSize: pair(o.palletSize, [1.2, 1]),
      }
    }),
    apronCorridor: num(f.apronCorridor, 0),
  }
}

function amrModuleOf(value: unknown): AmrModule | undefined {
  const m = obj(value)
  const quad = (q: unknown) => Array.isArray(q) && q.length === 4 && q.every((n) => typeof n === 'number')
  if (!Array.isArray(m.pickWalkways) || !Array.isArray(m.sections) || !Array.isArray(m.openings) || !quad(m.extent)) return undefined
  return {
    blocks: pair(m.blocks, [0, 0]),
    pickWalkways: (m.pickWalkways as unknown[]).filter((x): x is number => typeof x === 'number'),
    sections: (m.sections as unknown[]).map((s) => pair(s, [0, 0])),
    openings: (m.openings as unknown[]).filter(quad) as [number, number, number, number][],
    crossAisles: Array.isArray(m.crossAisles) ? (m.crossAisles as unknown[]).filter((z): z is number => typeof z === 'number') : [],
    extent: m.extent as [number, number, number, number],
    inductTables: Array.isArray(m.inductTables) ? ((m.inductTables as unknown[]).filter(quad) as [number, number, number, number][]) : [],
  }
}

export function inEquipmentOpening(layout: SiteLayout, x: number, z: number, pad = 0): boolean {
  const contains = ([x0, x1, z0, z1]: readonly number[]) => x > x0 - pad && x < x1 + pad && z > z0 - pad && z < z1 + pad
  if (layout.amrModule?.openings.some(contains)) return true
  for (const component of layout.components?.values() ?? []) {
    if (isShuttleComponent(component) && component.geometry &&
      (contains(component.geometry.structure) || component.geometry.openings?.some(contains))) return true
  }
  return false
}

/** Rendering-only dimensions, the same for every building. */
export const DOOR = {
  width: 3.2,
  height: 4.2,
  /** How far the dock apron extends into the building. */
  apron: 6,
} as const

/** Wall thickness used for the envelope render. */
export const WALL = 0.4

type Raw = Record<string, unknown>
const obj = (v: unknown): Raw => (v && typeof v === 'object' && !Array.isArray(v) ? (v as Raw) : {})
const num = (v: unknown, fallback: number) => (typeof v === 'number' && Number.isFinite(v) ? v : fallback)
const pair = (v: unknown, fallback: [number, number]): [number, number] =>
  Array.isArray(v) && v.length === 2 && v.every((n) => typeof n === 'number') ? [v[0], v[1]] : fallback
const vec3 = (v: unknown): Vec3 | undefined =>
  Array.isArray(v) && v.length === 3 && v.every((n) => typeof n === 'number' && Number.isFinite(n))
    ? ([...v] as Vec3)
    : undefined
const rect = (v: unknown): Rect | undefined => {
  const r = obj(v)
  if (!Array.isArray(r.x) || !Array.isArray(r.z)) return undefined
  return { x: pair(r.x, [0, 0]), z: pair(r.z, [0, 0]), cols: num(r.cols, 1), rows: num(r.rows, 1) }
}

const CACHE = new WeakMap<object, SiteLayout>()

/** The building a dataset describes. Memoised per bundle: it is read on every frame path. */
type LayoutInput = Pick<Dataset, 'meta' | 'master'> & { components?: FacilityComponents }

export function layoutOf(ds: LayoutInput): SiteLayout {
  const cached = CACHE.get(ds.meta)
  if (cached) return cached
  const built = buildLayout(ds)
  CACHE.set(ds.meta, built)
  return built
}

function declaredBoxes(value: unknown): DeclaredBox[] | undefined {
  if (!Array.isArray(value)) return undefined
  return value.map((entry) => {
    const box = obj(entry)
    const position = vec3(box.position)
    const size = vec3(box.size)
    if (!position || !size || size.some((n) => n <= 0)) {
      throw new Error('Declared plan boxes require finite positions and positive dimensions.')
    }
    return { id: String(box.id ?? ''), position, size,
      kind: typeof box.kind === 'string' ? box.kind : undefined,
      color: typeof box.color === 'string' ? box.color : undefined,
      locationIds: Array.isArray(box.locationIds) ? box.locationIds.filter((id): id is string => typeof id === 'string') : undefined,
      levels: Array.isArray(box.levels) ? box.levels.map(bayLevel) : undefined,
    }
  })
}

const LEVEL_KINDS: readonly BayLevel['kind'][] = ['shelf', 'pallet', 'floor']

function bayLevel(entry: unknown): BayLevel {
  const level = obj(entry)
  const kind = level.kind as BayLevel['kind']
  if (!LEVEL_KINDS.includes(kind) || typeof level.y !== 'number' || !Number.isFinite(level.y)) {
    throw new Error('Bay levels require a kind of shelf, pallet or floor and a finite height.')
  }
  const ids = Array.isArray(level.locationIds) ? level.locationIds.filter((id): id is string => typeof id === 'string') : []
  return { kind, y: level.y, locationIds: ids }
}

function buildLayout({ meta, master, components }: LayoutInput): SiteLayout {
  const raw = obj(meta.layout)
  // A building the generator composed has its own cameras, chips and flights; any other is framed from its locations.
  const imported = !isGeneratedBuilding(meta)
  const size = vec3(raw.buildingSize) ?? master.facility.size ?? [180, 12, 90]
  const [width, height, depth] = size
  const locations = Object.values(master.locations)

  const outline: Point2[] = Array.isArray(raw.outline) && raw.outline.length >= 4
    ? (raw.outline as unknown[]).map((p) => pair(p, [0, 0]))
    : [[0, 0], [width, 0], [width, depth], [0, depth]]

  const doors: Door[] = locations
    .filter((l) => l.type === 'DOCK_IN' || l.type === 'DOCK_OUT')
    .map((l) => ({ id: l.id, kind: l.type === 'DOCK_IN' ? 'in' as const : 'out' as const, x: l.pos[0], z: l.pos[2] }))
    .sort((a, b) => a.x - b.x)

  const st = obj(raw.storage)
  const aisleCount = num(st.aisle_count, 24)
  const storageZ = pair(st.z, [30, 80])
  const storage = {
    aisleCount,
    x0: num(st.x0, 20),
    pitch: num(st.pitch, 6.5),
    z: storageZ,
    reserveLevels: Array.isArray(st.reserve_levels) ? (st.reserve_levels as number[]) : [1, 2, 3],
    levelHeight: num(st.level_height, 2.4),
    bayWidth: num(st.bay_width, 2.7),
    bayDepth: num(st.bay_depth, 1.2),
    blockTops: Array.isArray(st.blockTops)
      ? (st.blockTops as number[])
      : Array.from({ length: aisleCount }, () => storageZ[1]),
  }

  const pk = obj(raw.pack)
  // A building without a pack line declares no benches.
  const pack = Array.isArray(pk.xs) && pk.xs.length > 0
    ? {
        xs: [...(pk.xs as number[])],
        positions: Array.isArray(pk.positions) ? pk.positions.map(vec3).filter((p): p is Vec3 => p !== undefined) : undefined,
        z: num(pk.z, 19.5),
        benchSize: vec3(pk.benchSize) ?? [4.5, 1, 2.2],
        buildSize: pair(pk.buildSize, [1.2, 1]),
        queueGap: num(pk.queueGap, 0.6),
      }
    : undefined

  const yd = obj(raw.yard)
  const yard = Array.isArray(yd.z)
    ? {
        z: pair(yd.z, [-72, -6]),
        slotCount: num(yd.slot_count, 0),
        slotSpacing: num(yd.slot_spacing, 9.5),
        slotX0: num(yd.slot_x0, 18),
        slotZ: num(yd.slot_z, -56),
        gate: (([x, z]) => ({ x, z }))(pair(yd.gate, [width / 2, -66])),
        gateThroat: num(yd.gate_throat, 13),
        roadZ: num(obj(raw.corridors).yardRoad, -34),
      }
    : undefined

  const layout: SiteLayout = {
    profile: typeof raw.profile === 'string' ? raw.profile : imported ? 'imported' : 'standard',
    size,
    outline,
    schematic: raw.mode === 'inferred',
    envelopeHeight: typeof raw.envelopeHeight === 'number' && raw.envelopeHeight > 0 ? raw.envelopeHeight : undefined,
    doors,
    // `rackRuns` is the former name of `storage.bays`, still read.
    bays: declaredBoxes(obj(raw.storage).bays) ?? declaredBoxes(raw.rackRuns),
    // Site-map fixtures may be descriptive (`{type, zone}`) rather than boxes; only boxes draw.
    fixtures: declaredBoxes(Array.isArray(raw.fixtures)
      ? raw.fixtures.filter((f) => vec3(obj(f).position) && vec3(obj(f).size))
      : undefined),
    receiving: rect(raw.receiving),
    stage: rect(raw.stage),
    pack,
    storage,
    standClearance: num(raw.standClearance, 0.8),
    yard,
    cameras: [],
    zoneAnchors: [],
    floorCenter: [width / 2, 0, depth / 2],
    components: components ?? componentRegistry.read(raw.components, master.locations),
    models: readModelPlacements(raw.models),
    outbound: frontEndOf(raw.outbound) ?? frontEndOf(obj(raw.amrModule).frontEnd),
    amrModule: amrModuleOf(raw.amrModule),
  }
  layout.cameras = imported ? importedCameras(raw, size, locations) : generatedCameras(layout)
  const machineTypes = new Set(Object.values(master.resources ?? {}).map(resource => resource.equipment))
  const pickZone = layout.amrModule ? moduleCamera(layout.amrModule) : robotZoneCamera(locations)
  if (pickZone) layout.cameras.push(machineTypes.has('PICK_CART') && !machineTypes.has('AMR')
    ? { ...pickZone, id: 'pick-aisles', label: 'Pick aisles' }
    : pickZone)
  for (const component of layout.components?.values() ?? []) {
    if (!isShuttleComponent(component) || !component.geometry) continue
    const [x0, x1, z0] = component.geometry.structure
    const height = component.geometry.levelY0 + component.geometry.levelPitch * component.geometry.levels
    layout.cameras.push({ id: component.id, label: 'Shuttle storage', position: [x0 - 13, height + 5, z0 - 19], target: [(x0 + x1) / 2, height / 3, z0 + 6] })
  }
  const belt = layout.outbound?.belt.path
  if (belt?.length && raw.outbound) {
    const [x, z, y] = belt[1] ?? belt[0]
    const nearest = locations.filter(loc => loc.type === 'GTP_STATION')
      .sort((a,b) => Math.abs(a.pos[0]-x) - Math.abs(b.pos[0]-x))[0]
    const cx = nearest?.pos[0] ?? x
    const cz = nearest?.pos[2] ?? z
    layout.cameras.push({ id: 'outbound', label: 'Takeaway belt', position: [cx + 10, y + 10, cz - 12], target: [cx, y, cz] })
  }
  layout.zoneAnchors = imported ? importedAnchors(locations) : generatedAnchors(layout)
  void height
  return layout
}

// -- derived geometry --------------------------------------------------------------------

/** Centreline of a back-to-back rack block. */
export function rackBlockX(layout: SiteLayout, aisle: number): number {
  return layout.storage.x0 + aisle * layout.storage.pitch
}

/**
 * Which way a rack run extends from its picking face: inward, toward the block centre.
 * Faces sit on the aisle-facing surface, so the racking is drawn behind them.
 */
export function rackInwardX(layout: SiteLayout, aisle: number, faceX: number): number {
  return Math.sign(rackBlockX(layout, aisle) - faceX) * (layout.standClearance + layout.storage.bayDepth / 2)
}

/** Whether the parking row has a bay at pitch index `i`; the gate lane has none. */
export function isYardBay(layout: SiteLayout, i: number): boolean {
  const y = layout.yard
  if (!y) return false
  return i >= 0 && i < y.slotCount && Math.abs(y.slotX0 + i * y.slotSpacing - y.gate.x) >= y.gateThroat
}

/** Bounds of the outline — the rectangle the building fits in. */
export function outlineBounds(layout: SiteLayout): { x0: number; x1: number; z0: number; z1: number } {
  const xs = layout.outline.map((p) => p[0])
  const zs = layout.outline.map((p) => p[1])
  return { x0: Math.min(...xs), x1: Math.max(...xs), z0: Math.min(...zs), z1: Math.max(...zs) }
}

export function wallDisplayHeight(layout: SiteLayout, startZ: number, endZ: number) {
  if (layout.envelopeHeight !== undefined) return layout.envelopeHeight
  const cutaway = layout.bays?.length && startZ === endZ && startZ === outlineBounds(layout).z0 &&
    !layout.doors.some(door => Math.abs(door.z - startZ) < 0.5)
  return cutaway ? 0.5 : 5.5
}

/** The outline's edges, each once, in order round the building. */
export function outlineEdges(layout: SiteLayout): [Point2, Point2][] {
  const pts = layout.outline
  return pts.map((p, i) => [p, pts[(i + 1) % pts.length]] as [Point2, Point2]).filter(([a, b]) => a[0] !== b[0] || a[1] !== b[1])
}

/** Whether a floor point is inside the outline (even–odd rule). */
export function insideOutline(layout: SiteLayout, x: number, z: number): boolean {
  let inside = false
  const pts = layout.outline
  for (let i = 0, j = pts.length - 1; i < pts.length; j = i++) {
    const [xi, zi] = pts[i]
    const [xj, zj] = pts[j]
    if (zi > z !== zj > z && x < ((xj - xi) * (z - zi)) / (zj - zi) + xi) inside = !inside
  }
  return inside
}

// -- cameras and zone chips --------------------------------------------------------------

/** One entry per named view; the positions depend on the building. */
export const CAMERA_VIEWS: { id: string; label: string }[] = [
  { id: 'overview', label: 'Overview' },
  { id: 'shipping', label: 'Shipping' },
  { id: 'receiving', label: 'Receiving' },
  { id: 'pack', label: 'Pack' },
  { id: 'yard', label: 'Yard' },
]

const mid = (r: [number, number]) => (r[0] + r[1]) / 2

/**
 * Views of a generated building, from the features they frame.
 *
 * Authored against the standard 180 × 90 m building and expressed relative to what each
 * one looks at, so the standard building gets exactly the views it always had and a wider,
 * deeper or notched one gets the same shots of its own docks, pack line and yard. The
 * overview stands back by the building's span: a building half as big again is framed from
 * half as far again.
 */
/**
 * The robot zone: from the front cross-aisle, looking up the walkway in the middle
 * of the zone, low enough to see a robot at a face and the person picking into it. Found from
 * the pick stands, which exist only when the roster has robots, so no other building gains a
 * view. Which walkway is busiest is a fact about the day rather than the building, so the view
 * takes the middle one, and a viewer orbits from there.
 */
function moduleCamera(module: AmrModule): CameraPreset {
  // Up the middle pick aisle from the apron, high enough to see over the shelving into the
  // aisles either side.
  const x = module.pickWalkways[Math.floor((module.pickWalkways.length - 1) / 2)]
  const front = module.extent[2]
  return { id: 'robots', label: 'Robot zone', position: [x - 6, 11, front - 14], target: [x, 0.5, front + 16] }
}

function robotZoneCamera(locations: Location[]): CameraPreset | undefined {
  const stands = locations.filter((l) => l.type === 'AMR_PICK_STAND' && l.aisle !== undefined)
  if (!stands.length) return undefined
  // A rack block has stands on both of its faces; a walkway runs between one block's east
  // stands and the next block's west stands.
  const east = new Map<number, number>()
  const west = new Map<number, number>()
  for (const { aisle, pos } of stands) {
    east.set(aisle!, Math.max(east.get(aisle!) ?? -Infinity, pos[0]))
    west.set(aisle!, Math.min(west.get(aisle!) ?? Infinity, pos[0]))
  }
  const blocks = [...east.keys()].sort((a, b) => a - b)
  const left = blocks[Math.floor((blocks.length - 1) / 2)]
  const right = blocks[blocks.indexOf(left) + 1]
  const x = right === undefined ? east.get(left)! + 1.5 : (east.get(left)! + west.get(right)!) / 2
  const front = Math.min(...stands.map((l) => l.pos[2]))
  return { id: 'robots', label: 'Robot zone', position: [x, 8, front - 10], target: [x, 0.5, front + 18] }
}

function generatedCameras(layout: SiteLayout): CameraPreset[] {
  const [width, , depth] = layout.size
  const scale = Math.max(width / 180, depth / 90)
  const outs = layout.doors.filter((d) => d.kind === 'out').map((d) => d.x)
  const outMid = outs.length ? (Math.min(...outs) + Math.max(...outs)) / 2 : width * 0.78
  const recv = layout.receiving ? [mid(layout.receiving.x), mid(layout.receiving.z)] : [width / 6, 16]
  const packX = packLineX(layout)
  const gateX = layout.yard?.gate.x ?? width / 2
  const roadZ = layout.yard?.roadZ ?? -34
  const overviewTarget: Vec3 = [width / 2 + 2, 2, (depth * 4) / 9]
  return [
    { id: 'overview', label: 'Overview', position: [overviewTarget[0] - 52 * scale, 162 * scale, -88 * scale], target: overviewTarget },
    // Look along the outbound dock face from the shipping end: trailers fill the
    // foreground while pack, storage and receiving recede behind them.
    { id: 'shipping', label: 'Shipping', position: [outMid + 45 * scale, 40 * scale, -36 * scale], target: [outMid - 5, 2, 0] },
    // Receiving: looking north-east across the inbound doors and the receiving floor, so
    // the whole chain is in one shot — trailer on a door, pallets landing on the floor,
    // reach trucks taking them to the racking behind.
    { id: 'receiving', label: 'Receiving', position: [recv[0] - 22, 30, -44], target: [recv[0], 2, recv[1]] },
    { id: 'pack', label: sortsInstead(layout) ? 'Sort' : 'Pack', position: [packX, 15, -7], target: [packX, 1.5, 16] },
    { id: 'yard', label: 'Yard', position: [gateX, 54, roadZ - 94], target: [gateX, 0, roadZ] },
  ]
}

/** A study building sorts and builds pallets where another building packs. */
function sortsInstead(layout: SiteLayout): boolean {
  return !layout.pack && !!layout.outbound?.lanes.length
}

/** The middle of the pack line, or of the sort lanes standing in its place. */
function packLineX(layout: SiteLayout): number {
  const xs = layout.pack?.xs ?? layout.outbound?.lanes.map((l) => l.x) ?? []
  return xs.length ? mid([Math.min(...xs), Math.max(...xs)]) : layout.size[0] / 2
}

function generatedAnchors(layout: SiteLayout): SiteLayout['zoneAnchors'] {
  const [width] = layout.size
  const outs = layout.doors.filter((d) => d.kind === 'out').map((d) => d.x)
  const outMid = outs.length ? (Math.min(...outs) + Math.max(...outs)) / 2 : width * 0.78
  const recv = layout.receiving ? [mid(layout.receiving.x), mid(layout.receiving.z)] : [width / 6, 16]
  const packX = packLineX(layout)
  return [
    { code: 'R1', label: ZONES.R1, pos: [recv[0], 6.5, recv[1]] },
    { code: 'PR', label: ZONES.PR, pos: [width / 2 + 2, 8.5, mid(layout.storage.z)] },
    { code: 'PK', label: sortsInstead(layout) ? 'Sort' : ZONES.PK, pos: [packX, 5.0, 16] },
    { code: 'SS', label: ZONES.SS, pos: [outMid + 6, 6.5, 19] },
    { code: 'YD', label: ZONES.YD, pos: [layout.yard?.gate.x ?? width / 2, 4.0, -20] },
  ]
}

/** An imported building: quadrant views, pointed at its work areas where it names them. */
function importedCameras(raw: Raw, size: Vec3, locations: Location[]): CameraPreset[] {
  const [width, height, depth] = size
  const span = Math.max(width, depth)
  const cameras: CameraPreset[] = [
    { id: 'overview', label: 'Overview', position: [width / 2, Math.max(height * 5, span * 0.66), -depth * 0.72], target: [width / 2, 0, depth / 2] },
    { id: 'shipping', label: 'Shipping', position: [width * .72, span * .28, -span * .18], target: [width * .75, 1, depth * .2] },
    { id: 'receiving', label: 'Receiving', position: [width * .2, span * .24, -span * .15], target: [width * .25, 1, depth * .2] },
    { id: 'pack', label: 'Pack', position: [width * .5, span * .2, -span * .08], target: [width * .5, 1, depth * .5] },
    { id: 'yard', label: 'Yard', position: [width * .5, span * .3, -span * .22], target: [width * .5, 0, depth * .8] },
  ]

  const focus = (index: number, types: Set<Location['type']>): void => {
    const points = locations.filter((location) => types.has(location.type))
    if (!points.length) return
    const xs = points.map((location) => location.pos[0])
    const zs = points.map((location) => location.pos[2])
    const minX = Math.min(...xs), maxX = Math.max(...xs)
    const minZ = Math.min(...zs), maxZ = Math.max(...zs)
    const cx = (minX + maxX) / 2
    const cz = (minZ + maxZ) / 2
    // A minimum span keeps the camera outside neighboring racks when work points are close together.
    const focusSpan = Math.max(110, maxX - minX, maxZ - minZ)
    cameras[index].target = [cx, 1, cz]
    cameras[index].position = [cx - focusSpan * .16, Math.max(24, focusSpan * .45), minZ - Math.max(22, focusSpan * .35)]
  }
  focus(1, new Set<Location['type']>(['DOCK_OUT']))
  focus(2, new Set<Location['type']>(['RECEIVING', 'STAGE']))
  focus(3, new Set<Location['type']>(['PACK', 'PACK_INDUCT', 'PACK_BUILD']))
  focus(4, new Set<Location['type']>(['YARD_SLOT', 'GATE', 'DOCK_OUT']))

  // Newer imported bundles carry views compiled from location types or zone extents.
  // Replace the fallbacks only when the complete set is valid; a partial declaration
  // never corrupts them.
  const carried = Array.isArray(raw.views) ? raw.views : []
  const parsed: CameraPreset[] = []
  for (const item of carried) {
    const view = obj(item)
    const position = vec3(view.position)
    const target = vec3(view.target)
    if (typeof view.id !== 'string' || !view.id || typeof view.label !== 'string' || !position || !target) continue
    parsed.push({ id: view.id, label: view.label, position, target, evidence: obj(view.evidence) })
  }
  return parsed.length > 0 && parsed[0].id === 'overview' ? parsed : cameras
}

/** Chips for an imported building: the centroid of each zone's locations. */
function importedAnchors(locations: Location[]): SiteLayout['zoneAnchors'] {
  const byZone = new Map<string, { x: number; y: number; z: number; n: number }>()
  for (const location of locations) {
    const current = byZone.get(location.zone) ?? { x: 0, y: 0, z: 0, n: 0 }
    current.x += location.pos[0]
    current.y = Math.max(current.y, location.pos[1])
    current.z += location.pos[2]
    current.n += 1
    byZone.set(location.zone, current)
  }
  return [...byZone.entries()].map(([label, sum]) => ({
    code: label as ZoneCode,
    label,
    pos: [sum.x / sum.n, sum.y + 5, sum.z / sum.n] as Vec3,
  }))
}

/** Views for whatever building is loaded, or the standard set before one is. */
export function camerasOf(ds: Pick<Dataset, 'meta' | 'master'> | null | undefined): CameraPreset[] {
  return ds ? layoutOf(ds).cameras : CAMERA_VIEWS.map((v) => ({ ...v, position: [0, 0, 0], target: [0, 0, 0] }))
}
