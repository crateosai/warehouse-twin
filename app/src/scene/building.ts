/**
 * The building — floor, envelope, dock doors, pack benches, pallet stands, staging.
 *
 * Everything here is fixed geometry read from the bundle's layout, never from an event. It
 * is built once and only re-tinted when the palette changes. The envelope follows the
 * outline, so an L-shaped or notched building gets walls round its actual shape, and a
 * door is cut wherever the master data puts one on a wall.
 */

import * as THREE from 'three'

import { DOOR, WALL, outlineBounds, outlineEdges, wallDisplayHeight, type SiteLayout } from '../config/layout'
import type { Palette } from './palette'
import { addConveyor, addEquipmentBatches } from './conveyor'

export interface BuildingParts {
  group: THREE.Group
  /** doorId -> the frame mesh, so occupancy can tint it. */
  doorFrames: Map<string, THREE.Mesh>
  retint: (palette: Palette) => void
  dispose: () => void
}

function material(color: number, opts: { roughness?: number; opacity?: number } = {}) {
  return new THREE.MeshStandardMaterial({
    color,
    roughness: opts.roughness ?? 0.85,
    metalness: 0.02,
    transparent: opts.opacity !== undefined,
    opacity: opts.opacity ?? 1,
  })
}

/** The floor inside the outline, as rectangles: one per run of the back wall. */
export function floorStrips(layout: SiteLayout): { x0: number; x1: number; z: number; z0?: number }[] {
  // Split an orthogonal outline at every x boundary. A strip may start above z=0:
  // side-by-side sections of different depth can leave a notch at either end.
  const boundaries = [...new Set(layout.outline.map(([x]) => x))].sort((a, b) => a - b)
  const strips: { x0: number; x1: number; z: number; z0?: number }[] = []
  for (let index = 0; index < boundaries.length - 1; index += 1) {
    const x0 = boundaries[index], x1 = boundaries[index + 1]
    const middle = (x0 + x1) / 2
    const crossings = outlineEdges(layout)
      .filter(([a, b]) => a[1] === b[1] && middle > Math.min(a[0], b[0]) && middle < Math.max(a[0], b[0]))
      .map(([a]) => a[1]).sort((a, b) => a - b)
    for (let edge = 0; edge + 1 < crossings.length; edge += 2) {
      const z0 = crossings[edge], z1 = crossings[edge + 1]
      strips.push({ x0, x1, z: z1 - z0, ...(z0 === 0 ? {} : { z0 }) })
    }
  }
  if (strips.length) return strips
  const box = outlineBounds(layout)
  return [{ x0: box.x0, x1: box.x1, z: box.z1 - box.z0, ...(box.z0 === 0 ? {} : { z0: box.z0 }) }]
}

export function buildBuilding(layout: SiteLayout, palette: Palette): BuildingParts {
  const group = new THREE.Group()
  const bounds = outlineBounds(layout)
  const sizeX = bounds.x1 - bounds.x0
  const sizeZ = bounds.z1 - bounds.z0
  const doorFrames = new Map<string, THREE.Mesh>()
  const tinted: { mat: THREE.MeshStandardMaterial; token: keyof Palette }[] = []

  const add = (mesh: THREE.Mesh, token: keyof Palette) => {
    group.add(mesh)
    tinted.push({ mat: mesh.material as THREE.MeshStandardMaterial, token })
    return mesh
  }

  // -- ground and slab -----------------------------------------------------------------

  const ground = new THREE.Mesh(
    new THREE.PlaneGeometry(sizeX * 3, sizeZ * 4),
    material(palette.ground, { roughness: 1 }),
  )
  ground.rotation.x = -Math.PI / 2
  ground.position.set(bounds.x0 + sizeX / 2, -0.05, bounds.z0 + sizeZ / 2 - 20)
  add(ground, 'ground')

  // The slab is the outline's floor, strip by strip, so a notch is open ground rather than
  // a slab with nothing on it.
  for (const strip of floorStrips(layout)) {
    const slab = new THREE.Mesh(
      new THREE.BoxGeometry(strip.x1 - strip.x0, 0.2, strip.z),
      material(palette.slab, { roughness: 0.95 }),
    )
    slab.position.set((strip.x0 + strip.x1) / 2, -0.1, (strip.z0 ?? 0) + strip.z / 2)
    add(slab, 'slab')
  }

  // Imported plans can declare structural columns and interior wall segments.
  // Dimensions are supplied by the bundle; there are no client-specific constants here.
  for (const fixture of layout.fixtures ?? []) {
    // Columns take the safety colour so they never read as rack steel.
    const token = fixture.kind === 'wall' ? 'envelope' : 'standard'
    const mesh = new THREE.Mesh(new THREE.BoxGeometry(...fixture.size), material(palette[token], { roughness: 0.9 }))
    mesh.position.set(...fixture.position)
    mesh.name = fixture.id
    add(mesh, token)
  }

  // Zone floor patches make the plan legible from the iso camera.
  const patch = (x: [number, number], z: [number, number], token: keyof Palette, y = 0.02) => {
    const mesh = new THREE.Mesh(
      new THREE.PlaneGeometry(x[1] - x[0], z[1] - z[0]),
      material(palette[token], { roughness: 1, opacity: 0.55 }),
    )
    mesh.rotation.x = -Math.PI / 2
    mesh.position.set((x[0] + x[1]) / 2, y, (z[0] + z[1]) / 2)
    add(mesh, token)
  }
  if (layout.receiving) patch(layout.receiving.x, layout.receiving.z, 'stage-pad')
  if (layout.stage) patch(layout.stage.x, layout.stage.z, 'stage-pad')

  // -- envelope ------------------------------------------------------------------------
  // Low walls only: a full box would hide the operation. One wall per edge of the outline,
  // cut round every door that sits on it. Without the dock wall there is nothing for a
  // trailer to back against and a docked trailer reads as parked in open floor.

  const wallMat = material(palette.envelope, { roughness: 0.9, opacity: 0.35 })
  tinted.push({ mat: wallMat, token: 'envelope' })
  const wall = (x0: number, z0: number, x1: number, z1: number) => {
    const length = Math.hypot(x1 - x0, z1 - z0)
    if (length < 0.05) return
    const along = x1 !== x0
    const wallHeight = wallDisplayHeight(layout, z0, z1)
    const mesh = new THREE.Mesh(
      new THREE.BoxGeometry(along ? length + WALL : WALL, wallHeight, along ? WALL : length + WALL),
      wallMat,
    )
    mesh.position.set((x0 + x1) / 2, wallHeight / 2, (z0 + z1) / 2)
    group.add(mesh)
  }

  const doorHalf = (DOOR.width + 0.6) / 2
  for (const [a, b] of outlineEdges(layout)) {
    const alongX = a[1] === b[1]
    const lo = alongX ? Math.min(a[0], b[0]) : Math.min(a[1], b[1])
    const hi = alongX ? Math.max(a[0], b[0]) : Math.max(a[1], b[1])
    const fixed = alongX ? a[1] : a[0]
    const gaps = layout.doors
      .filter((d) => Math.abs((alongX ? d.z : d.x) - fixed) < 0.5)
      .map((d) => (alongX ? d.x : d.z))
      .filter((c) => c > lo && c < hi)
      .sort((p, q) => p - q)
    let cursor = lo
    for (const c of gaps) {
      const start = c - doorHalf
      if (start > cursor) alongX ? wall(cursor, fixed, start, fixed) : wall(fixed, cursor, fixed, start)
      cursor = c + doorHalf
    }
    if (cursor < hi) alongX ? wall(cursor, fixed, hi, fixed) : wall(fixed, cursor, fixed, hi)
  }

  // -- dock doors ----------------------------------------------------------------------

  // A doorway has to be a hole. This was one solid box the width and height of the door,
  // so every loader and reach truck that drove up to a door drove *into* it — which is
  // what the artifact in the receiving doors was. Now it is three bars around an opening:
  // two jambs and a header, with the dark reveal set back outside the wall line so
  // nothing travelling through the door can intersect it.
  const jambWidth = 0.3
  const jambGeom = new THREE.BoxGeometry(jambWidth, DOOR.height + 0.4, 0.5)
  const headerGeom = new THREE.BoxGeometry(DOOR.width + 0.6 + jambWidth, 0.4, 0.5)
  const revealGeom = new THREE.BoxGeometry(DOOR.width, DOOR.height, 0.06)

  for (const door of layout.doors) {
    for (const side of [-1, 1]) {
      const jamb = new THREE.Mesh(jambGeom, material(palette['dock-frame']))
      jamb.position.set(door.x + side * (DOOR.width / 2 + jambWidth / 2 + 0.15), DOOR.height / 2, door.z)
      add(jamb, 'dock-frame')
    }

    // The header carries the occupancy tint, so a door still reads as taken at a glance.
    const header = new THREE.Mesh(headerGeom, material(palette['dock-frame']))
    header.position.set(door.x, DOOR.height + 0.2, door.z)
    group.add(header)
    doorFrames.set(door.id, header)

    const reveal = new THREE.Mesh(revealGeom, material(palette['dock-open'], { roughness: 1 }))
    reveal.position.set(door.x, DOOR.height / 2, door.z - 0.28)
    add(reveal, 'dock-open')
  }

  // -- pack stations -------------------------------------------------------------------

  const pack = layout.pack
  for (const [x, , z] of pack?.positions ?? pack?.xs.map(x => [x, 0, pack.z]) ?? []) {
    const bench = new THREE.Mesh(
      new THREE.BoxGeometry(pack!.benchSize[0], pack!.benchSize[1], pack!.benchSize[2]),
      material(palette['pack-bench'], { roughness: 0.7 }),
    )
    bench.position.set(x, pack!.benchSize[1] / 2, z)
    add(bench, 'pack-bench')

    // A pallet stands beside each pack bench; finished cartons are stacked onto it and a
    // shipper takes it to staging when it fills. This is where a sorter loop and its twelve
    // discharge lanes used to be — the building is hand-worked, not automated, so no belt.
    const stand = new THREE.Mesh(
      new THREE.BoxGeometry(1.3, 0.12, 1.1),
      material(palette['pack-bench'], { roughness: 0.85 }),
    )
    stand.position.set(x + 3, 0.06, z - 2.6)
    add(stand, 'pack-bench')
  }

  // -- robot stations -------------------------------------------------------
  // A table of cartons built ahead beside each station's associate.

  for (const [x0, x1, z0, z1] of layout.amrModule?.inductTables ?? []) {
    const table = new THREE.Mesh(
      new THREE.BoxGeometry(x1 - x0, 0.85, z1 - z0),
      material(palette['pack-bench'], { roughness: 0.7 }),
    )
    table.position.set((x0 + x1) / 2, 0.425, (z0 + z1) / 2)
    add(table, 'pack-bench')
    const flats = new THREE.Mesh(
      new THREE.BoxGeometry((x1 - x0) * 0.7, 0.18, (z1 - z0) * 0.7),
      material(palette.carton, { roughness: 0.9 }),
    )
    flats.position.set((x0 + x1) / 2, 0.94, (z0 + z1) / 2)
    add(flats, 'carton')
  }

  addEquipmentBatches(layout.components?.values() ?? [], palette, add)

  const front = layout.outbound
  if (front?.belt.path.length) {
    const { path, width, clearance } = front.belt
    const geometry = { width, clearance, path: path.map(([x, z, y]): [number, number, number] => [x, y, z]) }
    addConveyor(geometry, palette, add, front.lanes.map(lane => ({ x: lane.x, z: lane.top, width: lane.width })))
    // Each sort lane is gravity roller from the sorter's edge down to its end, where the
    // palletizer stands with the pallets they build beside them. Its rollers are one instanced
    // mesh for every lane: a bar every 16 cm, just proud of the bed.
    const sortTop = path[path.length - 1][2]
    const rollers: THREE.Matrix4[] = []
    for (const lane of front.lanes) {
      addConveyor({
        width: lane.width, clearance,
        path: [[lane.x, sortTop, lane.top], [lane.x, sortTop - lane.drop, lane.end]],
      }, palette, add)
      const length = lane.top - lane.end
      for (let d = 0.08; d < length; d += 0.16) {
        rollers.push(new THREE.Matrix4().makeTranslation(lane.x, sortTop - (lane.drop * d) / length + 0.012, lane.top - d))
      }
      const [pw, pd] = lane.palletSize
      for (const [px, pz] of lane.pallets) {
        const pallet = new THREE.Mesh(new THREE.BoxGeometry(pw, 0.12, pd), material(palette.pallet, { roughness: 0.85 }))
        pallet.position.set(px, 0.06, pz)
        add(pallet, 'pallet')
      }
    }
    if (rollers.length) {
      const bars = new THREE.InstancedMesh(
        new THREE.BoxGeometry(front.lanes[0].width - 0.06, 0.03, 0.05),
        material(palette.conveyor, { roughness: 0.4 }),
        rollers.length,
      )
      rollers.forEach((m, i) => bars.setMatrixAt(i, m))
      bars.name = 'belt-roller'
      add(bars, 'conveyor')
    }
  }

  // -- yard apron ----------------------------------------------------------------------

  if (layout.yard) {
    const apron = new THREE.Mesh(
      new THREE.PlaneGeometry(sizeX, layout.yard.z[1] - layout.yard.z[0]),
      material(palette.ground, { roughness: 1 }),
    )
    apron.rotation.x = -Math.PI / 2
    apron.position.set(bounds.x0 + sizeX / 2, 0.0, (layout.yard.z[0] + layout.yard.z[1]) / 2)
    add(apron, 'ground')
  }

  const retint = (next: Palette) => {
    for (const { mat, token } of tinted) mat.color.setHex(next[token])
    for (const frame of doorFrames.values()) {
      const mat = frame.material as THREE.MeshStandardMaterial
      mat.color.setHex(next['dock-frame'])
    }
  }

  const dispose = () => {
    const geometries = new Set<THREE.BufferGeometry>()
    const materials = new Set<THREE.Material>()
    group.traverse((node) => {
      if (!(node instanceof THREE.Mesh)) return
      geometries.add(node.geometry)
      for (const material of Array.isArray(node.material) ? node.material : [node.material]) materials.add(material)
      if (node instanceof THREE.InstancedMesh) node.dispose()
    })
    for (const geometry of geometries) geometry.dispose()
    for (const material of materials) material.dispose()
  }

  return { group, doorFrames, retint, dispose }
}

/** Tint a door frame by whether a trailer is on it. */
export function setDoorOccupied(
  parts: BuildingParts,
  palette: Palette,
  doorId: string,
  occupied: boolean,
): void {
  const frame = parts.doorFrames.get(doorId)
  if (!frame) return
  const mat = frame.material as THREE.MeshStandardMaterial
  mat.color.setHex(occupied ? palette['conveyor-live'] : palette['dock-frame'])
}
