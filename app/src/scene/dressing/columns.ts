/**
 * Structural columns. A pallet-rack building's columns stand in the flue between
 * back-to-back runs, which is where this puts them: on every other rack block's centreline
 * at every third bay, a 13 × 10 m grid that never enters an aisle. Pilasters stand along the
 * walls on the same pitch. The front of house — docks, staging, pack — is a clear span, as
 * it is in the buildings it imitates, because that is where things turn. All of it is
 * invented, so a building whose plan was supplied or inferred gets none of it.
 */

import * as THREE from 'three'

import { inEquipmentOpening, outlineEdges, rackBlockX } from '../../config/layout'
import { boxes, dressing, type DressingModule } from './index'

const COLUMN = 0.4
const BAY_PITCH_M = 10

export const columns: DressingModule = {
  id: 'columns',
  castsShadow: true,
  build: ({ layout, palette }) => {
    const group = new THREE.Group()
    // A plan that declares any of its own structure gets no invented steel: its columns are
    // fixtures (building.ts), and one with none declared has none we know of.
    if (layout.schematic || layout.fixtures?.length || layout.bays?.length) return dressing(group, [])
    const steel = new THREE.MeshStandardMaterial({ color: palette.envelope, roughness: 0.55, metalness: 0.35 })
    const guard = new THREE.MeshStandardMaterial({ color: palette.standard, roughness: 0.6 })
    const height = layout.size[1] - 1
    const { storage } = layout
    const at: { x: number; y: number; z: number }[] = []
    for (let aisle = 0; aisle < storage.aisleCount; aisle += 2) {
      const top = storage.blockTops[aisle] ?? storage.z[1]
      for (let z = storage.z[0]; z <= top + 1e-6; z += BAY_PITCH_M) {
        if (!inEquipmentOpening(layout, rackBlockX(layout, aisle), z, COLUMN)) at.push({ x: rackBlockX(layout, aisle), y: height / 2, z })
      }
    }
    // Pilasters, inset on every wall but the dock face.
    for (const [a, b] of outlineEdges(layout)) {
      if (a[1] === 0 && b[1] === 0) continue
      const length = Math.hypot(b[0] - a[0], b[1] - a[1])
      const n = Math.max(1, Math.round(length / 13))
      for (let k = 0; k <= n; k += 1) {
        at.push({ x: a[0] + ((b[0] - a[0]) * k) / n, y: height / 2, z: a[1] + ((b[1] - a[1]) * k) / n })
      }
    }
    group.add(boxes([COLUMN, height, COLUMN], steel, at))
    // A painted guard at the foot of every freestanding column: the first thing a forklift
    // hits, and the only part of a column anyone looks at.
    group.add(boxes([COLUMN + 0.12, 1.2, COLUMN + 0.12], guard, at.map((p) => ({ ...p, y: 0.6 }))))
    return dressing(group, [{ material: steel, token: 'envelope' }, { material: guard, token: 'standard' }])
  },
}
