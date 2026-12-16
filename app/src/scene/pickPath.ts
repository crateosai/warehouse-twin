/**
 * Drawing a pinned actor's route on the floor.
 *
 * Selecting a picker and watching where they actually went is the aisle-level equivalent
 * of the yard diagnostic: it turns "that looks wrong" into something you can point at.
 *
 * Two layers: the whole route for the window, faint, so the shape of the tour reads at
 * once; and the portion already travelled, bright, so it reads against the clock. The
 * route itself comes from `runtime/route.ts`, which is pure — this file only renders it.
 */

import * as THREE from 'three'

import type { RouteData } from '../runtime/route'
import type { Vec3 } from '../contracts/replay'
import type { Palette } from './palette'

/** How far above the floor the route is drawn, so it does not z-fight with the slab. */
const FLOOR_OFFSET = 0.08

export interface PickPathParts {
  group: THREE.Group
  /** Rebuild for a newly pinned actor; pass null to clear. */
  show: (route: RouteData | null, palette: Palette) => void
  /** Split travelled from remaining at the current sim time. */
  setTime: (t: number) => void
  retint: (palette: Palette) => void
  dispose: () => void
}

export function buildPickPath(palette: Palette): PickPathParts {
  const group = new THREE.Group()

  const wholeMaterial = new THREE.LineBasicMaterial({
    color: palette.path,
    transparent: true,
    opacity: 0.28,
  })
  const doneMaterial = new THREE.LineBasicMaterial({ color: palette.path })

  const whole = new THREE.Line(new THREE.BufferGeometry(), wholeMaterial)
  const done = new THREE.Line(new THREE.BufferGeometry(), doneMaterial)
  whole.frustumCulled = false
  done.frustumCulled = false
  group.add(whole, done)

  // One instanced marker pool for the stops, sized to the longest tour we expect.
  const STOP_CAPACITY = 240
  const stopMesh = new THREE.InstancedMesh(
    new THREE.CylinderGeometry(0.28, 0.28, 0.06, 10),
    new THREE.MeshBasicMaterial({ color: palette.selected }),
    STOP_CAPACITY,
  )
  stopMesh.frustumCulled = false
  group.add(stopMesh)

  const hidden = new THREE.Object3D()
  hidden.scale.set(0, 0, 0)
  hidden.updateMatrix()
  const dummy = new THREE.Object3D()

  let current: RouteData | null = null

  const geometryFrom = (points: Vec3[]): THREE.BufferGeometry => {
    const array = new Float32Array(points.length * 3)
    points.forEach((p, i) => {
      array[i * 3] = p[0]
      array[i * 3 + 1] = FLOOR_OFFSET
      array[i * 3 + 2] = p[2]
    })
    const geometry = new THREE.BufferGeometry()
    geometry.setAttribute('position', new THREE.Float32BufferAttribute(array, 3))
    return geometry
  }

  const show = (route: RouteData | null, active: Palette) => {
    current = route
    whole.geometry.dispose()
    done.geometry.dispose()

    if (!route || route.points.length < 2) {
      whole.geometry = new THREE.BufferGeometry()
      done.geometry = new THREE.BufferGeometry()
      group.visible = false
      return
    }

    group.visible = true
    whole.geometry = geometryFrom(route.points)
    done.geometry = new THREE.BufferGeometry()

    route.stops.slice(0, STOP_CAPACITY).forEach((stop, i) => {
      dummy.position.set(stop.pos[0], FLOOR_OFFSET, stop.pos[2])
      dummy.rotation.set(0, 0, 0)
      dummy.scale.set(1, 1, 1)
      dummy.updateMatrix()
      stopMesh.setMatrixAt(i, dummy.matrix)
    })
    for (let i = route.stops.length; i < STOP_CAPACITY; i += 1) {
      stopMesh.setMatrixAt(i, hidden.matrix)
    }
    stopMesh.instanceMatrix.needsUpdate = true
    ;(stopMesh.material as THREE.MeshBasicMaterial).color.setHex(active.selected)
  }

  const setTime = (t: number) => {
    if (!current || current.points.length < 2) return
    // Points are in time order, so the travelled portion is a prefix.
    let count = 0
    while (count < current.times.length && current.times[count] <= t) count += 1
    done.geometry.dispose()
    done.geometry = count >= 2 ? geometryFrom(current.points.slice(0, count)) : new THREE.BufferGeometry()
  }

  const retint = (next: Palette) => {
    wholeMaterial.color.setHex(next.path)
    doneMaterial.color.setHex(next.path)
    ;(stopMesh.material as THREE.MeshBasicMaterial).color.setHex(next.selected)
  }

  const dispose = () => {
    whole.geometry.dispose()
    done.geometry.dispose()
    wholeMaterial.dispose()
    doneMaterial.dispose()
    stopMesh.geometry.dispose()
    ;(stopMesh.material as THREE.Material).dispose()
  }

  group.visible = false
  return { group, show, setTime, retint, dispose }
}
