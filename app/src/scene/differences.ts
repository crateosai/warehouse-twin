/** Positions and states compared at one replay time, never against end-of-day totals. */
import * as THREE from 'three'
import { displayPos } from '../runtime/reduce'
import type { WorldState } from '../contracts/replay'
import { actorDiffers } from './presentation'

export function buildDifferences(capacity: number, color: number) {
  const geometry = new THREE.TorusGeometry(1.3, 0.055, 4, 24)
  geometry.rotateX(Math.PI / 2)
  const material = new THREE.MeshBasicMaterial({ color, transparent: true, opacity: 0.85, depthWrite: false })
  const mesh = new THREE.InstancedMesh(geometry, material, Math.max(1, capacity))
  mesh.count = 0
  mesh.frustumCulled = false
  const pose = new THREE.Object3D()
  return { mesh, update(world: WorldState, other?: WorldState) {
    let count = 0
    if (other && world.t === other.t) for (const actor of Object.values(world.actors)) {
      if (!actor.visible || actor.carriedBy || !actorDiffers(actor, other.actors[actor.id]) || count >= capacity) continue
      const at = displayPos(actor)
      pose.position.set(at[0], 0.12, at[2]); pose.updateMatrix(); mesh.setMatrixAt(count++, pose.matrix)
    }
    mesh.count = count; mesh.instanceMatrix.needsUpdate = true
  }, dispose() { geometry.dispose(); material.dispose(); mesh.dispose() } }
}
