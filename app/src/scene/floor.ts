/**
 * The floor — what is painted on the concrete, and the shade everything standing on it casts.
 *
 * A real distribution centre is read from its floor: aisle numbers stencilled at the end of
 * each run, yellow lines either side of every aisle, a hatched apron in front of each door,
 * a dashed box round each floor-loaded zone. Drawing the same here
 * is what makes the model read as a building rather than boxes on a plane, and it does it
 * with one texture and one draw call.
 *
 * The floor texture includes contact shadows for fixed geometry. Moving actors omit these
 * baked shadows, keeping per-frame rendering costs stable as the actor count grows.
 *
 * Everything is read from the same master data and layout the building and the racking are
 * built from, so paint cannot disagree with steel. Colours come from the palette.
 */

import * as THREE from 'three'

import { DOOR, isYardBay, outlineBounds, outlineEdges, rackBlockX, rackInwardX, type SiteLayout } from '../config/layout'
import { planRows } from '../contracts/dimensions'
import type { MasterData } from '../contracts/replay'
import { floorStrips } from './building'
import type { Palette } from './palette'

export interface FloorParts {
  group: THREE.Group
  retint: (palette: Palette) => void
  dispose: () => void
}

/** Texture resolution, pixels per metre. Enough for a stencil to read from the pack camera. */
const PX_PER_M = 12
/** The largest canvas side a GPU is sure to take as a texture. */
const MAX_PX = 8192
/** The contact shade's resolution against the paint's: it is blurred anyway. */
const SHADE_SCALE = 0.25

const hex = (n: number) => `#${n.toString(16).padStart(6, '0')}`
const luminance = (n: number) => (((n >> 16) & 0xff) * 0.3 + ((n >> 8) & 0xff) * 0.59 + (n & 0xff) * 0.11) / 255

export function buildFloor(layout: SiteLayout, master: MasterData, palette: Palette): FloorParts {
  // The area painted: the building, its dock apron and the yard in front of it. It used to
  // be fixed when the module loaded, so a larger building was painted in one corner.
  const bounds = outlineBounds(layout)
  const X0 = bounds.x0 - 8
  const X1 = bounds.x1 + 8
  const Z0 = (layout.yard?.z[0] ?? bounds.z0) - 6
  const Z1 = bounds.z1 + 6
  const PX = Math.min(PX_PER_M, MAX_PX / Math.max(X1 - X0, Z1 - Z0))
  const canvas = document.createElement('canvas')
  canvas.width = Math.round((X1 - X0) * PX)
  canvas.height = Math.round((Z1 - Z0) * PX)
  const g = canvas.getContext('2d')!
  const shade = document.createElement('canvas')
  shade.width = Math.round(canvas.width * SHADE_SCALE)
  shade.height = Math.round(canvas.height * SHADE_SCALE)
  const px = (x: number) => (x - X0) * PX
  const pz = (z: number) => (z - Z0) * PX
  const m = (metres: number) => metres * PX
  const storage = layout.storage

  const locations = Object.values(master.locations)
  const faces = layout.bays ? [] : locations.filter((l) => l.type === 'EACH_PICK' || l.type === 'CASE_PICK')
  const bulk = locations.filter((l) => l.type === 'BULK_RESERVE')

  /**
   * Text laid on the floor so it reads from the default cameras, which all stand south of
   * the building looking north: world +x is screen left from there and near is low z, so
   * the canvas is seen turned half a circle, and the lettering is turned to match.
   */
  const stencil = (text: string, x: number, z: number, heightM: number, color: string, alpha: number) => {
    g.save()
    g.translate(px(x), pz(z))
    g.rotate(Math.PI)
    g.globalAlpha = alpha
    g.fillStyle = color
    g.font = `700 ${m(heightM)}px ui-sans-serif, system-ui, -apple-system, "Segoe UI", sans-serif`
    g.textAlign = 'center'
    g.textBaseline = 'middle'
    // Stencil letters are wide-set: the gaps are what a painter's template leaves.
    g.letterSpacing = `${m(heightM * 0.18)}px`
    g.fillText(text, 0, 0)
    g.restore()
  }

  const draw = (p: Palette) => {
    const dark = luminance(p.slab) < 0.5
    g.clearRect(0, 0, canvas.width, canvas.height)

    // -- the slab's saw-cut control joints, a six-metre grid: what makes concrete read as
    // concrete, and gives the eye a scale to measure the building by.
    const strips = floorStrips(layout)
    g.save()
    g.strokeStyle = hex(p['slab-line'])
    g.globalAlpha = dark ? 0.55 : 0.7
    g.lineWidth = Math.max(1, m(0.05))
    g.beginPath()
    for (const strip of strips) {
      for (let x = Math.ceil(strip.x0 / 6) * 6; x < strip.x1; x += 6) { g.moveTo(px(x), pz(strip.z0 ?? 0)); g.lineTo(px(x), pz((strip.z0 ?? 0) + strip.z)) }
      for (let z = Math.ceil(((strip.z0 ?? 0) + .001) / 6) * 6; z < (strip.z0 ?? 0) + strip.z; z += 6) { g.moveTo(px(strip.x0), pz(z)); g.lineTo(px(strip.x1), pz(z)) }
    }
    g.stroke()
    g.restore()

    // -- high-bay lamps: on a dark theme, a pool of light under each fitting on a 12 m grid,
    // which is what a DC's floor looks like at night and what keeps a dark slab from reading
    // as a hole. A light theme is already lit.
    if (dark) {
      g.save()
      const rgb = `${(p.envelope >> 16) & 0xff},${(p.envelope >> 8) & 0xff},${p.envelope & 0xff}`
      for (const strip of strips) for (let x = Math.ceil((strip.x0 - 9) / 12) * 12 + 9; x < strip.x1; x += 12) {
        for (let z = (strip.z0 ?? 0) + 9; z < (strip.z0 ?? 0) + strip.z; z += 12) {
          const r = g.createRadialGradient(px(x), pz(z), 0, px(x), pz(z), m(8))
          r.addColorStop(0, `rgba(${rgb},0.16)`)
          r.addColorStop(1, `rgba(${rgb},0)`)
          g.fillStyle = r
          g.fillRect(px(x - 8), pz(z - 8), m(16), m(16))
        }
      }
      g.restore()
    }

    // -- contact shade: blurred footprints under everything that stands still --------------
    // Drawn sharp at a quarter of the resolution, then laid down once through a blur: a
    // filter on the main canvas would blur each of fifteen hundred footprints on its own.
    const sg = shade.getContext('2d')!
    sg.setTransform(SHADE_SCALE, 0, 0, SHADE_SCALE, 0, 0)
    sg.clearRect(0, 0, canvas.width, canvas.height)
    sg.fillStyle = '#000'
    const pad = 0.35
    for (const run of layout.bays ?? []) {
      const [x,,z] = run.position, [sx,,sz] = run.size
      sg.fillRect(px(x-sx/2-pad), pz(z-sz/2-pad), m(sx+pad*2), m(sz+pad*2))
    }
    for (const face of faces) {
      const x = face.pos[0] + rackInwardX(layout, face.aisle ?? 0, face.pos[0])
      sg.fillRect(px(x - storage.bayDepth / 2 - pad), pz(face.pos[2] - storage.bayWidth / 2 - pad), m(storage.bayDepth + pad * 2), m(storage.bayWidth + pad * 2))
    }
    for (const loc of bulk) {
      const x = loc.pos[0] + rackInwardX(layout, loc.aisle ?? 0, loc.pos[0])
      const w = storage.bayDepth * 1.5
      sg.fillRect(px(x - w / 2 - pad), pz(loc.pos[2] - storage.bayWidth / 2 - pad), m(w + pad * 2), m(storage.bayWidth + pad * 2))
    }
    const pack = layout.pack
    for (const [x, , z] of pack?.positions ?? pack?.xs.map(x => [x, 0, pack.z]) ?? []) {
      sg.fillRect(px(x - pack!.benchSize[0] / 2 - pad), pz(z - pack!.benchSize[2] / 2 - pad), m(pack!.benchSize[0] + pad * 2), m(pack!.benchSize[2] + pad * 2))
    }
    // The walls throw a soft band along their foot — every wall but the dock face, which is
    // mostly door.
    for (const [a, b] of outlineEdges(layout)) {
      if (a[1] === 0 && b[1] === 0) continue
      const x0 = Math.min(a[0], b[0]), x1 = Math.max(a[0], b[0])
      const z0 = Math.min(a[1], b[1]), z1 = Math.max(a[1], b[1])
      sg.fillRect(px(x0 - 0.7), pz(z0 - 0.7), m(x1 - x0 + 1.4), m(z1 - z0 + 1.4))
    }
    g.save()
    g.globalAlpha = dark ? 0.55 : 0.28
    g.filter = `blur(${m(0.8)}px)`
    g.drawImage(shade, 0, 0, canvas.width, canvas.height)
    g.restore()

    const ink = hex(p.envelope)
    const line = hex(p.standard)
    const inkAlpha = dark ? 0.75 : 0.85

    for (const area of layout.bays ?? []) {
      const [w, , d] = area.size
      const [x, , z] = area.position
      const plan = planRows(w, d, area.levels?.every(l => l.kind !== 'shelf') ? 'palletRack' : 'shelving')
      const gap = Math.min(w, d) - 2 * plan.depth
      if (gap < 0.1) continue
      const width = plan.alongX ? w : gap
      const depth = plan.alongX ? gap : d
      g.save()
      g.translate(px(x - width / 2), pz(z - depth / 2))
      g.strokeStyle = line
      g.globalAlpha = 0.5
      g.lineWidth = Math.max(1, m(0.07))
      g.beginPath()
      g.rect(0, 0, m(width), m(depth))
      g.stroke()
      g.clip()
      g.beginPath()
      for (let u = -depth; u < width; u += 0.65) {
        g.moveTo(m(u), 0)
        g.lineTo(m(u + depth), m(depth))
      }
      g.stroke()
      g.restore()
    }

    // -- aisles: a line either side of the working aisle, its number at the south end -------
    // A block's lines run as far as its racking does: shorter where the back wall steps in.
    const byAisle = new Map<number, number[]>()
    for (const face of faces) {
      if (face.aisle === undefined) continue
      const list = byAisle.get(face.aisle) ?? []
      list.push(face.pos[0])
      byAisle.set(face.aisle, list)
    }
    const aisleZ0 = storage.z[0] - 1.5
    g.save()
    g.strokeStyle = line
    g.globalAlpha = dark ? 0.55 : 0.75
    g.lineWidth = m(0.12)
    for (const [aisle, xs] of byAisle) {
      const lo = Math.min(...xs)
      const hi = Math.max(...xs)
      if (hi - lo < 0.5) continue
      const aisleZ1 = (storage.blockTops[aisle] ?? storage.z[1]) + 1.5
      // Faces sit on the aisle-facing surface of each run, so the aisle is between them.
      for (const x of [lo + 0.25, hi - 0.25]) {
        g.beginPath()
        g.moveTo(px(x), pz(aisleZ0))
        g.lineTo(px(x), pz(aisleZ1))
        g.stroke()
      }
    }
    g.restore()
    // The number belongs to the opening, not the steel. Blocks stand a pitch apart, so the
    // aisle a face serves is centred half a pitch out from its block, on the face's side;
    // the two runs facing each other across it agree on that centre and count once.
    const aisleCentres: number[] = []
    for (const face of faces) {
      if (face.aisle === undefined) continue
      const x = rackBlockX(layout, face.aisle) + Math.sign(face.pos[0] - rackBlockX(layout, face.aisle)) * (storage.pitch / 2)
      if (!aisleCentres.some((c) => Math.abs(c - x) < 1)) aisleCentres.push(x)
    }
    aisleCentres.sort((a, b) => a - b).forEach((x, i) => {
      stencil(String(i + 1).padStart(2, '0'), x, aisleZ0 - 1.6, 1.5, ink, inkAlpha)
    })

    // -- zones: a dashed boundary. Their names are the chips over the scene, which read from
    // any angle; painted too, they said everything twice.
    const zone = (x: [number, number], z: [number, number]) => {
      g.save()
      g.strokeStyle = line
      g.globalAlpha = dark ? 0.45 : 0.6
      g.lineWidth = m(0.14)
      g.setLineDash([m(1.2), m(0.8)])
      g.strokeRect(px(x[0]), pz(z[0]), m(x[1] - x[0]), m(z[1] - z[0]))
      g.restore()
    }
    if (layout.receiving) zone(layout.receiving.x, layout.receiving.z)
    if (layout.stage) zone(layout.stage.x, [layout.stage.z[0] - 0.4, layout.stage.z[1] + 0.4])

    // -- bays: a painted box round every charge bay and pallet stand, so the places machines
    // park and freight waits are marked on the concrete the way a real floor marks them.
    g.save()
    g.strokeStyle = hex(p.standard)
    g.globalAlpha = dark ? 0.6 : 0.8
    g.lineWidth = m(0.08)
    for (const loc of locations) {
      // A robot's home spot and its stop at a station are robot-sized: boxed at a
      // lift truck's size, homes two metres apart drew over each other.
      if (loc.type === 'CHARGE' && loc.id.startsWith('CHG-R')) g.strokeRect(px(loc.pos[0] - 0.45), pz(loc.pos[2] - 0.45), m(0.9), m(0.9))
      else if (loc.type === 'CHARGE') g.strokeRect(px(loc.pos[0] - 1.1), pz(loc.pos[2] - 1.15), m(2.2), m(2.3))
      else if (loc.type === 'AMR_STATION') g.strokeRect(px(loc.pos[0] - 0.45), pz(loc.pos[2] - 0.45), m(0.9), m(0.9))
      // A station's queue is painted broken, a place to wait rather than to park.
      else if (loc.type === 'AMR_QUEUE') {
        g.setLineDash([m(0.15), m(0.12)])
        g.strokeRect(px(loc.pos[0] - 0.45), pz(loc.pos[2] - 0.45), m(0.9), m(0.9))
        g.setLineDash([])
      }
      else if (loc.type === 'PACK_BUILD' || loc.type === 'SORT_PALLET') g.strokeRect(px(loc.pos[0] - 0.8), pz(loc.pos[2] - 0.7), m(1.6), m(1.4))
    }
    g.restore()

    // -- docks: hatched keep-clear apron inside every door ---------------------------------
    g.save()
    g.globalAlpha = dark ? 0.5 : 0.7
    for (const { x } of layout.doors) {
      const w = DOOR.width
      const d = DOOR.apron * 0.5
      g.save()
      g.beginPath()
      g.rect(px(x - w / 2), pz(0.3), m(w), m(d))
      g.clip()
      g.strokeStyle = line
      g.lineWidth = m(0.3)
      for (let k = -d; k < w + d; k += 0.9) {
        g.beginPath()
        g.moveTo(px(x - w / 2 + k), pz(0.3))
        g.lineTo(px(x - w / 2 + k + d), pz(0.3 + d))
        g.stroke()
      }
      g.restore()
    }
    g.restore()

    // -- yard: the parking row and the road's centre line ----------------------------------
    const yard = layout.yard
    if (yard) {
      g.save()
      g.strokeStyle = ink
      g.globalAlpha = dark ? 0.8 : 1
      g.lineWidth = m(0.15)
      for (let i = 0; i <= yard.slotCount; i += 1) {
        // A line is a bay's edge, so it is painted only beside a bay: the gate lane stays clear.
        if (!isYardBay(layout, i - 1) && !isYardBay(layout, i)) continue
        const x = yard.slotX0 + (i - 0.5) * yard.slotSpacing
        g.beginPath()
        g.moveTo(px(x), pz(yard.slotZ - 9))
        g.lineTo(px(x), pz(yard.slotZ + 9))
        g.stroke()
      }
      g.strokeStyle = line
      g.setLineDash([m(3), m(3)])
      g.beginPath()
      g.moveTo(px(X0 + 4), pz(yard.roadZ))
      g.lineTo(px(X1 - 4), pz(yard.roadZ))
      g.stroke()
      g.restore()
    }
  }

  draw(palette)
  const texture = new THREE.CanvasTexture(canvas)
  texture.colorSpace = THREE.SRGBColorSpace
  texture.anisotropy = 8

  const material = new THREE.MeshBasicMaterial({ map: texture, transparent: true, depthWrite: false, toneMapped: false })
  const plane = new THREE.Mesh(new THREE.PlaneGeometry(X1 - X0, Z1 - Z0), material)
  plane.rotation.x = -Math.PI / 2
  // PlaneGeometry's top edge (+y) turns to −z, and the canvas's first row is its top edge:
  // so the first row lies at Z0, as `pz` assumes.
  plane.position.set((X0 + X1) / 2, 0.03, (Z0 + Z1) / 2)
  plane.renderOrder = 1
  const group = new THREE.Group()
  group.add(plane)

  return {
    group,
    retint: (next) => {
      draw(next)
      texture.needsUpdate = true
    },
    dispose: () => {
      texture.dispose()
      material.dispose()
      plane.geometry.dispose()
    },
  }
}
