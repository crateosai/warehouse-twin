import { positive, position, record } from './component.ts'
import type { Vec3 } from './replay.ts'

type Footprint = [number, number, number, number]

export interface ShuttleGeometry {
  structure: Footprint
  openings?: Footprint[]
  aisleXs: number[]
  levels: number
  positions: number
  depths: number
  levelY0: number
  levelPitch: number
  positionPitch: number
  depthDx: number[]
  tote: Vec3
  lifts: { x: number; z: number; aisle: number; kind: 'in' | 'out' }[]
  bufferZ: number
  tracks: { path: Vec3[]; width: number }[]
  counters: Vec3[]
}

const finite = (value: unknown): value is number => typeof value === 'number' && Number.isFinite(value)
const sequence = (value: unknown): value is number[] => Array.isArray(value) && value.length > 0 && value.every(finite)
const count = (value: unknown): value is number => positive(value) && Number.isSafeInteger(value)
const footprint = (value: unknown): value is Footprint => sequence(value) && value.length === 4 && value[0] < value[1] && value[2] < value[3]

export function readShuttleGeometry(id: string, input: unknown, positionCount: number): ShuttleGeometry | undefined {
  if (input === undefined) return undefined
  const invalid = () => new Error(`shuttle ${id}: invalid rack, lift, track or counter geometry`)
  if (!record(input)) throw invalid()
  const { structure, openings, aisleXs, levels, positions, depths, levelY0, levelPitch, positionPitch, depthDx, tote, lifts, bufferZ, tracks, counters } = input
  if (!footprint(structure) || (openings !== undefined && (!Array.isArray(openings) || !openings.every(footprint))) ||
    !sequence(aisleXs) || !count(levels) || !count(positions) || !count(depths) ||
    aisleXs.length * 2 * levels * positions * depths !== positionCount ||
    !positive(levelY0) || !positive(levelPitch) || !positive(positionPitch) || !sequence(depthDx) ||
    depthDx.length !== depths || !position(tote) || !tote.every(positive) ||
    !depthDx.every((distance, index) => distance > tote[0] / 2 + 0.12 && (!index || distance > depthDx[index - 1])) ||
    !finite(bufferZ) || bufferZ >= structure[2] ||
    !Array.isArray(lifts) || !Array.isArray(tracks) || !Array.isArray(counters) || !counters.every(position)) throw invalid()
  const shafts = lifts.map<ShuttleGeometry['lifts'][number]>(value => {
    if (!record(value) || !finite(value.x) || !finite(value.z) || !finite(value.aisle) ||
      !Number.isSafeInteger(value.aisle) || value.aisle < 0 || value.aisle >= aisleXs.length ||
      (value.kind !== 'in' && value.kind !== 'out')) throw invalid()
    return { x: value.x, z: value.z, aisle: value.aisle, kind: value.kind }
  })
  const conveyors = tracks.map(value => {
    if (!record(value) || !positive(value.width) || !Array.isArray(value.path) ||
      value.path.length < 2 || !value.path.every(position)) throw invalid()
    return { width: value.width, path: value.path }
  })
  return { structure, openings, aisleXs, levels, positions,
    depths, levelY0, levelPitch, positionPitch, depthDx, tote, lifts: shafts, bufferZ, tracks: conveyors, counters }
}

export function shuttleSlotPosition(geometry: ShuttleGeometry, index: number): Vec3 {
  const depth = index % geometry.depths
  const row = Math.floor(index / geometry.depths)
  const positionIndex = row % geometry.positions
  const tier = Math.floor(row / geometry.positions)
  const level = tier % geometry.levels
  const rack = Math.floor(tier / geometry.levels)
  const direction = rack % 2 === 0 ? -1 : 1
  return [geometry.aisleXs[Math.floor(rack / 2)] + direction * geometry.depthDx[depth],
    geometry.levelY0 + level * geometry.levelPitch, geometry.structure[2] + (positionIndex + 0.5) * geometry.positionPitch]
}
