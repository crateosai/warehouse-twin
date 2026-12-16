/**
 * The parapet: an opaque coping along the top of every wall. The walls are drawn low and
 * translucent so the operation shows through them; the coping is what still says where the
 * building ends, and it follows the outline round every notch.
 */

import * as THREE from 'three'

import { WALL, outlineEdges, wallDisplayHeight } from '../../config/layout'
import { boxes, dressing, type DressingModule } from './index'

export const parapet: DressingModule = {
  id: 'parapet',
  castsShadow: false,
  build: ({ layout, palette }) => {
    const group = new THREE.Group()
    const coping = new THREE.MeshStandardMaterial({ color: palette.envelope, roughness: 0.7, metalness: 0.2 })
    const at = outlineEdges(layout).map(([a, b]) => {
      const along = a[1] === b[1]
      const length = Math.hypot(b[0] - a[0], b[1] - a[1]) + WALL * 2
      return { x: (a[0] + b[0]) / 2, y: wallDisplayHeight(layout, a[1], b[1]) + 0.12, z: (a[1] + b[1]) / 2, sx: along ? length : 1, sz: along ? 1 : length }
    })
    group.add(boxes([1, 0.24, 1], coping, at.map((p) => ({ ...p, sx: p.sx === 1 ? WALL * 1.8 : p.sx, sz: p.sz === 1 ? WALL * 1.8 : p.sz }))))
    return dressing(group, [{ material: coping, token: 'envelope' }])
  },
}
