/**
 * Dock equipment on every door: the leveller plate on the floor inside, a shelter round the
 * opening and a pair of bumpers outside, and a dock light on its arm beside it. What makes a
 * hole in a wall read as a loading dock rather than a doorway.
 */

import * as THREE from 'three'

import { DOOR } from '../../config/layout'
import { boxes, dressing, type DressingModule } from './index'

export const docks: DressingModule = {
  id: 'docks',
  castsShadow: true,
  build: ({ layout, palette }) => {
    const group = new THREE.Group()
    const plate = new THREE.MeshStandardMaterial({ color: palette['dock-frame'], roughness: 0.45, metalness: 0.6 })
    const rubber = new THREE.MeshStandardMaterial({ color: palette.tire, roughness: 0.95 })
    const shelter = new THREE.MeshStandardMaterial({ color: palette['dock-open'], roughness: 0.9 })
    const lamp = new THREE.MeshStandardMaterial({ color: palette.highlight, roughness: 0.4, emissive: palette.highlight, emissiveIntensity: 0.6 })
    const doors = layout.doors
    const half = DOOR.width / 2
    group.add(boxes([2.2, 0.04, 2.4], plate, doors.map((d) => ({ x: d.x, y: 0.05, z: d.z + 1.35 }))))
    group.add(boxes([0.28, 0.45, 0.14], rubber, doors.flatMap((d) => [-1, 1].map((s) => ({ x: d.x + s * (half - 0.4), y: 0.9, z: d.z - 0.32 })))))
    // The shelter's side curtains and header, outside the wall line.
    group.add(boxes([0.35, DOOR.height + 0.3, 0.6], shelter, doors.flatMap((d) => [-1, 1].map((s) => ({ x: d.x + s * (half + 0.5), y: (DOOR.height + 0.3) / 2, z: d.z - 0.55 })))))
    group.add(boxes([DOOR.width + 1.35, 0.5, 0.6], shelter, doors.map((d) => ({ x: d.x, y: DOOR.height + 0.55, z: d.z - 0.55 }))))
    group.add(boxes([0.12, 0.12, 0.9], lamp, doors.map((d) => ({ x: d.x + half + 1.1, y: 3.2, z: d.z + 0.45 }))))
    return dressing(group, [
      { material: plate, token: 'dock-frame' },
      { material: rubber, token: 'tire' },
      { material: shelter, token: 'dock-open' },
      { material: lamp, token: 'highlight' },
    ])
  },
}
