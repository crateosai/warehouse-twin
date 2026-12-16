/**
 * Racking — every storage bay in a handful of draw calls.
 *
 * Thousands of bays as individual meshes would spend the whole frame budget before a
 * single actor moved, so every part of every bay goes into a few shared `InstancedMesh`es.
 * The renderer and pick events use the same master-data positions, so a pick face
 * is drawn where pickers stop.
 *
 * One bay renderer serves every layout. A bay is a footprint plus the locations stacked in
 * it — declared by an imported plan, or one per floor face in a grounded layout — and its
 * levels come from those locations: pick bins become shelving, reserve positions become
 * beamed pallet levels, a floor case pick becomes a pallet on the floor.
 */

import { dimensions, storageModules } from '../contracts/dimensions'
import * as THREE from 'three'

import { rackInwardX, type BayLevel, type DeclaredBox, type SiteLayout } from '../config/layout'
import type { Location, MasterData } from '../contracts/replay'
import { SURFACE, hash01, vary } from './materials'
import { mixHex, type Palette } from './palette'

export interface RackingParts {
  group: THREE.Group
  /** Floor pick faces, in instance order — the heatmap indexes this. */
  faceLocationIds: string[]
  faces: THREE.InstancedMesh
  retint: (palette: Palette) => void
  /** Colour the floor faces by pick activity across the window. */
  applyHeatmap: (density: Record<string, number>, palette: Palette, enabled: boolean) => void
}

const UP = new THREE.Object3D()

function place(mesh: THREE.InstancedMesh, index: number, x: number, y: number, z: number, sx: number, sy: number, sz: number) {
  UP.position.set(x, y, z)
  UP.scale.set(sx, sy, sz)
  UP.rotation.set(0, 0, 0)
  UP.updateMatrix()
  mesh.setMatrixAt(index, UP.matrix)
}

/** A grounded layout's bays: one per floor face, holding the reserve positions above it. */
function groundedBays(layout: SiteLayout, locations: Location[]): DeclaredBox[] {
  const { bayWidth, bayDepth } = layout.storage
  const bays = new Map<string, DeclaredBox & { locationIds: string[] }>()
  for (const location of locations) {
    if (!['EACH_PICK', 'CASE_PICK', 'RACK_RESERVE'].includes(location.type)) continue
    const [x, , z] = location.pos
    const key = `${x.toFixed(2)}|${z.toFixed(2)}`
    let bay = bays.get(key)
    if (!bay) {
      bay = { id: key, position: [x + rackInwardX(layout, location.aisle ?? 0, x), 0, z], size: [bayDepth, 1, bayWidth], locationIds: [] }
      bays.set(key, bay)
    }
    bay.locationIds.push(location.id)
  }
  return [...bays.values()]
}

/** `inventoryGrounding` is the bundle's word for its opening stock (meta.grounding.inventory). */
export function buildRacking(layout: SiteLayout, master: MasterData, palette: Palette, inventoryGrounding?: string): RackingParts {
  const schematic = layout.schematic
  const STORAGE = layout.storage
  const group = new THREE.Group()

  const locations = Object.values(master.locations)
  const floorFaces = locations.filter((l) => l.type === 'EACH_PICK' || l.type === 'CASE_PICK')
  const bulk = locations.filter((l) => l.type === 'BULK_RESERVE')

  const bayW = STORAGE.bayWidth
  const bayD = STORAGE.bayDepth
  // Drawn from the opening inventory so the building starts stocked rather than empty.
  const stocked = new Set<string>()
  for (const key of Object.keys(master.inventory)) {
    if (master.inventory[key] > 0) stocked.add(key.slice(0, key.indexOf('|')))
  }

  // Declared bays from an imported plan, else one per floor face. A schematic layout without
  // declared bays has no physical bays at all and is drawn as calm runs further down.
  const bays = layout.bays ?? (schematic ? undefined : groundedBays(layout, locations))
  const shelving = bays ? buildShelving(bays, master, palette, !!layout.bays, inventoryGrounding === 'modeled' ? undefined : stocked) : undefined
  if (shelving) group.add(shelving.group)
  const loadColor = new THREE.Color()

  // -- bulk floor stacks ---------------------------------------------------------------
  // Non-racked: pallets stacked on each other up to the SKU's stack height.

  const bulkMat = new THREE.MeshStandardMaterial({ color: 0xffffff, ...SURFACE.cardboard })
  const bulkGeom = new THREE.BoxGeometry(Math.min(bayD, dimensions.pallet.depth[1]), 1.15, Math.min(bayW, dimensions.pallet.span[1]))
  const bulkStacked = bulk.filter((l) => stocked.has(l.id))
  const maxStack = 3
  const bulkBlocks = new THREE.InstancedMesh(bulkGeom, bulkMat, Math.max(bulkStacked.length * maxStack, 1))

  let bulkIndex = 0
  const bulkTone: number[] = []
  for (const loc of bulkStacked) {
    const [x0, , z] = loc.pos
    const x = x0 + rackInwardX(layout, loc.aisle ?? 0, x0)
    const high = Math.min(loc.stackMax ?? maxStack, maxStack)
    for (let level = 0; level < high; level += 1) {
      place(bulkBlocks, bulkIndex, x, 0.6 + level * 1.2, z, 1, 1, 1)
      bulkTone.push(hash01(`${loc.id}:${level}`))
      bulkIndex += 1
    }
  }
  const toneBulk = (p: Palette) => {
    bulkTone.forEach((u, i) => bulkBlocks.setColorAt(i, loadColor.setHex(vary(p.bulk, u, 0.12))))
    if (bulkBlocks.instanceColor) bulkBlocks.instanceColor.needsUpdate = true
  }
  toneBulk(palette)
  bulkBlocks.count = bulkIndex
  bulkBlocks.instanceMatrix.needsUpdate = true
  if (!schematic) group.add(bulkBlocks)

  // -- floor pick faces ----------------------------------------------------------------
  // Their own mesh: they carry per-instance colour for the pick-density heatmap. The
  // shelving already draws the stock, so they only show while the heatmap is on.

  const faceMat = new THREE.MeshStandardMaterial({ color: 0xffffff, roughness: 0.85 })
  const faceGeom = new THREE.BoxGeometry(bayD, 0.9, bayW * 0.92)
  const faces = new THREE.InstancedMesh(faceGeom, faceMat, Math.max(floorFaces.length, 1))
  const faceColor = new THREE.Color()

  floorFaces.forEach((face: Location, i) => {
    const [x, , z] = face.pos
    place(faces, i, x + rackInwardX(layout, face.aisle ?? 0, x), 0.45, z, 1, 1, 1)
    faceColor.setHex(face.type === 'EACH_PICK' ? palette.carton : palette['carton-alt'])
    faces.setColorAt(i, faceColor)
  })
  faces.instanceMatrix.needsUpdate = true
  if (faces.instanceColor) faces.instanceColor.needsUpdate = true
  faces.visible = false
  if (!schematic && !layout.bays) group.add(faces)

  // Inferred coordinates describe logical ordering, not individual physical rack bays.
  // Draw one calm, continuous run per compiled lane instead of turning every WMS address
  // into steelwork. Grounded site maps retain the detailed bay rendering above.
  const schematicMaterial = new THREE.MeshStandardMaterial({
    color: palette['rack-beam'], roughness: 0.78, metalness: 0.04,
  })
  const schematicGeometry = new THREE.BoxGeometry(1, 1, 1)
  const runGroups = new Map<string, Location[]>()
  for (const location of locations) {
    if (!['EACH_PICK', 'CASE_PICK', 'RACK_RESERVE'].includes(location.type)) continue
    const key = `${location.zone}\u0000${location.pos[0]}`
    const run = runGroups.get(key) ?? []
    run.push(location)
    runGroups.set(key, run)
  }
  const schematicRuns = new THREE.InstancedMesh(
    schematicGeometry,
    schematicMaterial,
    Math.max(runGroups.size, 1),
  )
  let runIndex = 0
  for (const run of runGroups.values()) {
    const x = run.reduce((sum, location) => sum + location.pos[0], 0) / run.length
    const lo = Math.min(...run.map((location) => location.pos[2]))
    const hi = Math.max(...run.map((location) => location.pos[2]))
    place(
      schematicRuns,
      runIndex,
      x,
      0.22,
      (lo + hi) / 2,
      bayD,
      0.44,
      Math.max(bayW, hi - lo + bayW),
    )
    runIndex += 1
  }
  schematicRuns.count = runIndex
  schematicRuns.instanceMatrix.needsUpdate = true
  if (!shelving) group.add(schematicRuns)

  const faceLocationIds = floorFaces.map((f) => f.id)
  const baseFaceTypes = floorFaces.map((f) => f.type)

  const retint = (next: Palette) => {
    toneBulk(next)
    schematicMaterial.color.setHex(next['rack-beam'])
    shelving?.retint(next)
    for (let i = 0; i < faceLocationIds.length; i += 1) {
      faceColor.setHex(baseFaceTypes[i] === 'EACH_PICK' ? next.carton : next['carton-alt'])
      faces.setColorAt(i, faceColor)
    }
    if (faces.instanceColor) faces.instanceColor.needsUpdate = true
  }

  // Everything the heatmap is not about — uprights, beams, shelves, the pallets stored
  // above the pick faces — fades back while it is on. The reserve levels sit directly in
  // front of the floor faces from most angles, so at full strength they hide the very
  // thing the overlay exists to show.
  // Stored stock turns into a faint ghost rather than disappearing, so the shelves still
  // read as stocked while the overlay is on. It is kept well below the steel's opacity and
  // never writes depth, so it barely tints the floor and occludes nothing behind it.
  const ghosted = [bulkBlocks, ...(shelving?.stock ?? [])]
    .map((mesh) => mesh.material as THREE.MeshStandardMaterial)
  const dimmable: { material: THREE.MeshStandardMaterial; key: keyof Palette }[] = [
    { material: schematicMaterial, key: 'rack-beam' },
    ...(shelving?.steel ?? []),
  ]

  const seeThrough = (material: THREE.MeshStandardMaterial, on: boolean, opacity: number) => {
    material.opacity = on ? opacity : 1
    // Toggling `transparent` changes which shader three compiles for the material, and
    // it will not notice on its own: without needsUpdate the opacity above is simply
    // ignored and the racking stays solid. This is why the last attempt looked like it
    // had not been applied at all.
    if (material.transparent !== on) {
      material.transparent = on
      material.needsUpdate = true
    }
    // Faded racking must not occlude the faces behind it, which is the whole point.
    material.depthWrite = !on
  }

  const fade = (next: Palette, on: boolean) => {
    faces.visible = on
    for (const material of ghosted) seeThrough(material, on, 0.1)
    for (const { material, key } of dimmable) {
      const base = next[key]
      material.color.setHex(on ? mixHex(base, next.ground, 0.85) : base)
      seeThrough(material, on, 0.12)
    }
  }

  const applyHeatmap = (
    density: Record<string, number>,
    next: Palette,
    enabled: boolean,
  ) => {
    fade(next, enabled)
    if (!enabled) {
      retint(next)
      return
    }
    let peak = 0
    for (const id of faceLocationIds) {
      const value = density[id] ?? 0
      if (value > peak) peak = value
    }
    for (let i = 0; i < faceLocationIds.length; i += 1) {
      const value = density[faceLocationIds[i]] ?? 0
      const u = peak > 0 ? value / peak : 0
      faceColor.setHex(mixHex(next['heat-low'], next['heat-high'], u))
      faces.setColorAt(i, faceColor)
    }
    if (faces.instanceColor) faces.instanceColor.needsUpdate = true
  }

  return { group, faceLocationIds, faces, retint, applyHeatmap }
}

/**
 * A bay's levels read from its locations, for a bay that does not declare them: floor bins
 * make a shelving section, a floor case pick a floor pallet, each reserve height a pallet
 * level. A bay with nothing in it is empty shelving.
 */
export function levelsOf(located: Location[]): BayLevel[] {
  const levels: BayLevel[] = []
  const bins = located.filter((l) => l.type === 'EACH_PICK')
  const cases = located.filter((l) => l.type === 'CASE_PICK')
  if (bins.length) levels.push({ kind: 'shelf', y: 0, locationIds: [...bins, ...cases].map((l) => l.id) })
  else if (cases.length) levels.push({ kind: 'floor', y: 0, locationIds: cases.map((l) => l.id) })
  const reserve = new Map<number, string[]>()
  for (const l of located) {
    if (l.type === 'RACK_RESERVE') reserve.set(l.pos[1], [...(reserve.get(l.pos[1]) ?? []), l.id])
  }
  for (const [y, ids] of [...reserve].sort((a, b) => a[0] - b[0])) levels.push({ kind: 'pallet', y, locationIds: ids })
  return levels.length ? levels : [{ kind: 'shelf', y: 0, locationIds: [] }]
}

/**
 * Levels follow the declared locations. Uprights, decks and containers are modeled
 * within each footprint and do not add addresses to the inventory ledger.
 *
 * - a `shelf` level is a shelving section: light-gauge posts, closely spaced shelves, and
 *   cartons on each when it holds bins;
 * - a `pallet` level is a pair of load beams, a deck, a pallet;
 * - a `floor` level is a pallet standing on the floor.
 *
 * A bay with reserve levels is pallet racking (heavy uprights, beams); a bay without is
 * pick shelving. A mixed bay is pallet racking with shelving below its first beam.
 */
function buildShelving(
  bays: DeclaredBox[],
  master: MasterData,
  palette: Palette,
  declared: boolean,
  stocked?: Set<string>,
) {
  const group = new THREE.Group()
  const RACK_POST = 0.08
  const SHELF_POST = 0.04
  const BEAM = [0.05, 0.1] as const
  const DECK = 0.035
  const PICK_PITCH = 0.42
  const PICK_TOP = dimensions.shelving.height[1]
  // Without an opening snapshot (`stocked` absent: the bundle's stock is modeled) nothing
  // says which positions are empty, so they are drawn occupied rather than as a building
  // with nothing above the floor.
  const shelfTone = (p: Palette) => mixHex(p['rack-upright'], 0xc8ced4, 0.7)
  const rackPostMat = new THREE.MeshStandardMaterial({ color: palette['rack-upright'], ...SURFACE.paintedSteel })
  const beamMat = new THREE.MeshStandardMaterial({ color: palette['rack-beam'], ...SURFACE.paintedSteel })
  const shelfMat = new THREE.MeshStandardMaterial({ color: shelfTone(palette), ...SURFACE.paintedSteel })
  const cartonMat = new THREE.MeshStandardMaterial({ color: 0xffffff, ...SURFACE.cardboard })
  const woodMat = new THREE.MeshStandardMaterial({
    color: mixHex(palette.pallet, palette.tire, 0.45),
    ...SURFACE.wood,
  })
  const rackPosts: number[][] = []
  const shelfPosts: number[][] = []
  const beams: number[][] = []
  const decks: number[][] = []
  const cartons: { box: number[]; tone: number; token: 'carton' | 'pallet' | 'tote' | 'bin' | 'inside' }[] = []
  const pallets: number[][] = []
  const load = (id: string, x: number, y: number, z: number, sx: number, sz: number) => {
    sx = Math.min(sx, dimensions.pallet.span[1])
    sz = Math.min(sz, dimensions.pallet.depth[1])
    const h = 0.8 + 0.4 * hash01(`${id}:h`)
    pallets.push([x, y + 0.07, z, sx * 0.88, 0.14, sz * 0.88])
    cartons.push({ box: [x, y + 0.14 + h / 2, z, sx * 0.82, h, sz * 0.82], tone: hash01(id), token: 'pallet' })
  }
  const uprights = (
    target: number[][],
    x: number,
    z: number,
    sx: number,
    sz: number,
    base: number,
    top: number,
    post: number,
  ) => {
    for (const dx of [-1, 1])
      for (const dz of [-1, 1]) {
        target.push([
          x + (dx * (sx - post)) / 2,
          (base + top) / 2,
          z + (dz * (sz - post)) / 2,
          post,
          top - base,
          post,
        ])
      }
  }
  for (const bay of bays) {
    const levels =
      bay.levels ?? levelsOf((bay.locationIds ?? []).map((id) => master.locations[id]).filter(Boolean))
    const palletLevels = levels.filter((l) => l.kind === 'pallet').sort((a, b) => a.y - b.y)
    const floor = levels.find((l) => l.kind === 'floor')
    if (floor || palletLevels.length) {
      for (const { x, z, sx, sz, alongX, span, depth } of storageModules(bay.position, bay.size, 'palletRack')) {
        if (floor) load(floor.locationIds[0] ?? bay.id, x, floor.y, z, sx, sz)
        if (!palletLevels.length) continue
        uprights(rackPosts, x, z, sx, sz, 0, palletLevels[palletLevels.length - 1].y + 1.5, RACK_POST)
        for (const { y, locationIds } of palletLevels) {
          for (const side of [-1, 1]) {
            const offset = (side * (depth - BEAM[0])) / 2
            beams.push([
              alongX ? x : x + offset,
              y - BEAM[1] / 2,
              alongX ? z + offset : z,
              alongX ? span : BEAM[0],
              BEAM[1],
              alongX ? BEAM[0] : span,
            ])
          }
          decks.push([x, y, z, sx, DECK, sz])
          if (!stocked || locationIds.some((id) => stocked.has(id)))
            load(locationIds[0] ?? bay.id, x, y + DECK / 2, z, sx, sz)
        }
      }
    }

    for (const shelf of levels.filter((l) => l.kind === 'shelf')) {
      const next = levels.reduce((min, l) => (l.y > shelf.y ? Math.min(min, l.y) : min), Infinity)
      const top = Math.min(shelf.y + PICK_TOP, next - 0.15, declared ? bay.size[1] - DECK : Infinity)
      if (top <= shelf.y + 0.08) continue
      const occupied = shelf.locationIds.some((id) => !stocked || stocked.has(id))
      let index = 0
      for (const { x, z, sx, sz, alongX, span, depth } of storageModules(bay.position, bay.size, 'shelving')) {
        const key = bay.id + ':' + index++
        uprights(shelfPosts, x, z, sx, sz, shelf.y, top + DECK, SHELF_POST)
        for (let y = shelf.y + 0.08, level = 0; y <= top - PICK_PITCH + 1e-6; y += PICK_PITCH, level++) {
          decks.push([x, y, z, sx, DECK, sz])
          if (!occupied) continue
          const slots = Math.max(1, Math.floor((span - 0.08) / 0.32))
          for (let k = 0; k < slots; k++) {
            const u = hash01(key + ':' + level + ':' + k)
            if (u < 0.19 && k > 0) continue
            const type = u < 0.45 ? 'carton' : u < 0.72 ? 'bin' : 'tote'
            const limits = dimensions[type]
            const pitch = (span * 0.88) / slots
            const w = Math.min(limits.span[1], pitch * (0.75 + 0.2 * u))
            const d = Math.min(limits.depth[1], depth * (0.62 + 0.27 * u))
            const h = Math.min(limits.height[1], PICK_PITCH * (0.36 + 0.4 * hash01(key + ':' + k + ':' + level)))
            const offset = pitch * (k + 0.5 - slots / 2)
            const cx = alongX ? x + offset : x,
              cz = alongX ? z : z + offset
            const wx = alongX ? w : d,
              wz = alongX ? d : w
            const base = y + DECK / 2
            cartons.push({ box: [cx, base + h / 2, cz, wx, h, wz], tone: u, token: type })
            if (type !== 'carton') {
              cartons.push({ box: [cx, base + h, cz, wx * 1.04, 0.023, wz * 1.04], tone: u, token: type })
              cartons.push({
                box: [cx, base + h + 0.012, cz, wx * 0.87, 0.003, wz * 0.87],
                tone: u,
                token: 'inside',
              })
            }
          }
        }
        decks.push([x, top, z, sx, DECK, sz])
      }
    }
  }
  const instanced = (name: string, boxes: number[][], material: THREE.MeshStandardMaterial) => {
    const mesh = new THREE.InstancedMesh(new THREE.BoxGeometry(1, 1, 1), material, Math.max(boxes.length, 1))
    boxes.forEach((b, i) => place(mesh, i, b[0], b[1], b[2], b[3], b[4], b[5]))
    mesh.name = name
    mesh.count = boxes.length
    mesh.instanceMatrix.needsUpdate = true
    mesh.castShadow = true
    mesh.receiveShadow = true
    group.add(mesh)
    return mesh
  }
  instanced('rack-uprights', rackPosts, rackPostMat)
  instanced('shelf-posts', shelfPosts, shelfMat)
  instanced('beams', beams, beamMat)
  instanced('decks', decks, shelfMat)
  const stock = instanced(
    'stock',
    cartons.map((c) => c.box),
    cartonMat,
  )
  const bases = instanced('pallets', pallets, woodMat)
  const color = new THREE.Color()
  const retint = (next: Palette) => {
    rackPostMat.color.setHex(next['rack-upright'])
    beamMat.color.setHex(next['rack-beam'])
    shelfMat.color.setHex(shelfTone(next))
    woodMat.color.setHex(mixHex(next.pallet, next.tire, 0.45))
    const colors = { carton: next.carton, pallet: next.pallet, bin: 0x3687ac, tote: 0x477b70, inside: 0x203d47 }
    cartons.forEach((c, i) =>
      stock.setColorAt(i, color.setHex(vary(colors[c.token], c.tone, c.token === 'pallet' ? 0.14 : 0.16))),
    )
    if (stock.instanceColor) stock.instanceColor.needsUpdate = true
  }
  retint(palette)
  return {
    group,
    retint,
    stock: [stock, bases],
    steel: [
      { material: rackPostMat, key: 'rack-upright' as keyof Palette },
      { material: beamMat, key: 'rack-beam' as keyof Palette },
      { material: shelfMat, key: 'rack-upright' as keyof Palette },
    ],
  }
}
