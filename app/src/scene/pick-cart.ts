import * as THREE from 'three'
import { mergeGeometries } from 'three/addons/utils/BufferGeometryUtils.js'
import type { Vec3 } from '../contracts/replay'

const length = 1.2
const width = 0.6
const decks = [0.84, 0.3]

export const CART_HANDLE_OFFSET = -(length / 2 + 0.38)
export const CART_LOAD_SCALE: Vec3 = [0.8, 0.6, 0.66]
export const CART_LOAD_SLOTS: Vec3[] = decks.flatMap(y => [0.45, 0.15, -0.15, -0.45].map((z): Vec3 => [0, y + 0.02, z]))

export function pickCartGeometry(): THREE.BufferGeometry {
  const box = (size: Vec3, at: Vec3) => new THREE.BoxGeometry(...size).translate(...at)
  const post = 0.03
  const top = 1.02
  const hx = (width - post) / 2
  const hz = (length - post) / 2
  const parts: THREE.BufferGeometry[] = decks.map(y => box([width, 0.03, length], [0, y, 0]))
  parts.push(box([width, post, post], [0, top, -hz - 0.06]))
  for (const x of [-hx, hx]) {
    parts.push(box([post, post, 0.09], [x, top, -hz - 0.03]))
    for (const z of [-hz, hz]) {
      parts.push(box([post, top - 0.1, post], [x, (top + 0.1) / 2, z]))
      parts.push(new THREE.CylinderGeometry(0.05, 0.05, 0.04, 10).rotateZ(Math.PI / 2).translate(x, 0.05, z))
    }
  }
  const assembly = mergeGeometries(parts)
  for (const part of parts) part.dispose()
  return assembly
}
