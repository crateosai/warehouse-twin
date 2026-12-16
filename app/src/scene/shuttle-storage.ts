import * as THREE from 'three'
import { mergeGeometries } from 'three/addons/utils/BufferGeometryUtils.js'
import type { WarehouseComponent } from '../contracts/component'
import type { MasterData, TwinEvent, Vec3, WorldState } from '../contracts/replay'
import { shuttleSlotPosition, type ShuttleGeometry } from '../contracts/shuttle-geometry'
import { isShuttleComponent } from '../contracts/shuttle-storage'
import { indexShuttleMotions, liftMachineId, shuttleMachineId } from '../runtime/shuttle-motion'
import { addEquipmentBatches } from './conveyor'
import type { Palette } from './palette'

const plate = (size: Vec3, at: Vec3) => new THREE.BoxGeometry(...size).translate(...at)

function assembly(parts: THREE.BufferGeometry[]): THREE.BufferGeometry {
  const made = mergeGeometries(parts)
  for (const part of parts) part.dispose()
  return made
}

function toteShell([width, height, length]: Vec3): THREE.BufferGeometry {
  const wall = Math.min(width, height, length) * 0.055
  const parts = [plate([width, wall, length], [0, wall / 2, 0])]
  for (const side of [-1, 1]) {
    parts.push(plate([wall, height, length], [side * (width - wall) / 2, height / 2, 0]))
    parts.push(plate([width - 2 * wall, height, wall], [0, height / 2, side * (length - wall) / 2]))
  }
  return assembly(parts)
}

function shuttleBody(geometry: ShuttleGeometry): THREE.BufferGeometry {
  const width = (geometry.depthDx[0] - geometry.tote[0] / 2 - 0.12) * 2
  const length = geometry.tote[2] + 0.26
  const parts = [plate([width, 0.11, length], [0, -0.06, 0])]
  for (const direction of [-1, 1]) {
    for (const end of [-1, 1]) parts.push(plate([0.04, 0.05, 0.1], [direction * (width / 2 + 0.02), -0.05, end * (length / 2 - 0.09)]))
    parts.push(plate([width, 0.05, 0.03], [0, 0.02, direction * (geometry.tote[2] / 2 + 0.035)]))
  }
  return assembly(parts)
}

function liftDeck(geometry: ShuttleGeometry): THREE.BufferGeometry {
  const [width, , length] = geometry.tote
  return assembly([plate([width + 0.06, 0.035, length + 0.06], [0, -0.0225, 0]),
    ...[-1, 1].map(direction => plate([0.03, 0.18, 0.16], [direction * (width / 2 + 0.025), 0.07, 0]))])
}

function rackParts(geometry: ShuttleGeometry, box: (token: keyof Palette, center: Vec3, dimensions: Vec3) => void): void {
  const [x0, x1, z0, z1] = geometry.structure
  const rackTop = geometry.levelY0 + (geometry.levels - 1) * geometry.levelPitch + geometry.tote[1] + 0.14
  const halfAisle = geometry.depthDx[0] - geometry.tote[0] / 2
  const rackBack = geometry.depthDx[geometry.depths - 1] + geometry.tote[0] / 2
  const midpoint = (z0 + z1) / 2
  const frames = Array.from({ length: Math.ceil(geometry.positions / 5) }, (_, i) => z0 + i * 5 * geometry.positionPitch)
  frames.push(z1)
  for (const aisle of geometry.aisleXs) {
    for (const side of [-1, 1]) {
      for (const z of frames) {
        for (const edge of [halfAisle, rackBack]) {
          box('rack-upright', [aisle + side * edge, rackTop / 2, z], [0.07, rackTop, 0.07])
        }
      }
      for (let level = 0; level < geometry.levels; level++) {
        const y = geometry.levelY0 + level * geometry.levelPitch
        box('rack-beam', [aisle + side * (halfAisle + rackBack) / 2, y - 0.025, midpoint], [rackBack - halfAisle, 0.05, z1 - z0])
        box('conveyor', [aisle + side * (halfAisle - 0.075), y - 0.06, (geometry.bufferZ + z1) / 2], [0.055, 0.055, z1 - geometry.bufferZ])
      }
    }
  }
  for (const z of frames) box('rack-upright', [(x0 + x1) / 2, rackTop, z], [x1 - x0, 0.06, 0.06])
  for (const lift of geometry.lifts) {
    const spacing = geometry.tote[0] + 0.12
    for (const side of [-1, 1]) box('conveyor', [lift.x + side * spacing / 2, rackTop / 2, lift.z], [0.05, rackTop, 0.2])
    box('rack-beam', [lift.x, rackTop - 0.05, lift.z], [spacing + 0.1, 0.1, 0.2])
  }
  for (const [x, y, z] of geometry.counters) {
    box('pack-bench', [x, y - 0.025, z], [0.65, 0.05, 0.62])
    for (const side of [-1, 1]) {
      for (const end of [-1, 1]) box('conveyor', [x + side * 0.28, y / 2, z + end * 0.26], [0.045, y, 0.045])
    }
  }
}

export function buildShuttleScene(components: Iterable<WarehouseComponent>, master: MasterData, palette: Palette, events: readonly TwinEvent[] = []) {
  const banks = Array.from(components).filter(isShuttleComponent).flatMap(component => component.geometry
    ? [{ ...component, geometry: component.geometry }]
    : [])
  if (!banks.length) return undefined

  const group = new THREE.Group()
  group.name = 'shuttle-storage'
  const materials = new Map<THREE.MeshStandardMaterial, keyof Palette>()
  const geometries = new Set<THREE.BufferGeometry>()
  const material = (token: keyof Palette) => {
    const value = new THREE.MeshStandardMaterial({ color: palette[token], roughness: 0.62, metalness: 0.12 })
    materials.set(value, token)
    return value
  }
  const add = (mesh: THREE.Mesh, token: keyof Palette) => {
    group.add(mesh)
    geometries.add(mesh.geometry)
    materials.set(mesh.material as THREE.MeshStandardMaterial, token)
  }
  const transform = new THREE.Object3D()
  const cube = new THREE.BoxGeometry(1, 1, 1)
  const state = banks.map(component => {
    const geometry = component.geometry
    const boxes = new Map<keyof Palette, THREE.Matrix4[]>()
    rackParts(geometry, (token, center, dimensions) => {
      transform.position.set(...center)
      transform.scale.set(...dimensions)
      transform.updateMatrix()
      const matrices = boxes.get(token) ?? []
      matrices.push(transform.matrix.clone())
      boxes.set(token, matrices)
    })
    for (const [token, matrices] of boxes) {
      const batch = new THREE.InstancedMesh(cube, material(token), matrices.length)
      batch.name = `${component.id}:frame:${token}`
      matrices.forEach((matrix, index) => batch.setMatrixAt(index, matrix))
      batch.instanceMatrix.needsUpdate = true
      batch.computeBoundingSphere()
      add(batch, token)
    }
    const opening = master.shuttleStorage?.[component.id]?.totes ?? []
    const totes = new THREE.InstancedMesh(toteShell(geometry.tote), material('carton'), opening.length)
    totes.name = `${component.id}:stored-totes`
    totes.count = opening.length
    totes.frustumCulled = false
    totes.instanceMatrix.setUsage(THREE.DynamicDrawUsage)
    add(totes, 'carton')
    const poses = indexShuttleMotions(events, component.id, geometry)
    const shuttles = new THREE.InstancedMesh(shuttleBody(geometry), material('standard'), geometry.aisleXs.length * geometry.levels)
    const lifts = new THREE.InstancedMesh(liftDeck(geometry), material('standard'), geometry.lifts.length)
    for (const mesh of [shuttles, lifts]) {
      mesh.instanceMatrix.setUsage(THREE.DynamicDrawUsage)
      mesh.frustumCulled = false
      add(mesh, 'standard')
    }
    return { ...component, totes, last: new Float64Array(opening.length).fill(-2), poses, shuttles, lifts, time: NaN }
  })
  const transferDecks = banks.map(component => ({
    ...component,
    belts: component.geometry.tracks.map(track => ({ ...track, clearance: 2.6 })),
  }))
  addEquipmentBatches(transferDecks, palette, add, 'flush')

  function apply(world: WorldState) {
    let stored = 0
    let running = 0
    for (const bank of state) {
      const shuttle = world.shuttleStorage?.get(bank.id)
      if (!shuttle) continue
      let changed = false
      for (const [id, index] of shuttle.toteIndex) {
        const arrival = shuttle.incoming.get(id)
        const position = arrival && arrival.at <= world.t ? arrival.position : shuttle.positions[index]
        if (position >= 0) stored++
        if (position === bank.last[index]) continue
        bank.last[index] = position
        changed = true
        if (position >= 0) {
          transform.position.set(...shuttleSlotPosition(bank.geometry, position))
          transform.scale.set(1, 1, 1)
        } else {
          transform.position.set(0, 0, 0)
          transform.scale.set(0, 0, 0)
        }
        transform.updateMatrix()
        bank.totes.setMatrixAt(index, transform.matrix)
      }
      if (changed) bank.totes.instanceMatrix.needsUpdate = true
      const { geometry } = bank
      transform.scale.set(1, 1, 1)
      for (const [aisle, x] of geometry.aisleXs.entries()) {
        for (let level = 0; level < geometry.levels; level++) {
          const z = bank.poses(shuttleMachineId(aisle, level), world.t)
          if (z !== undefined) running++
          if (bank.time === world.t) continue
          transform.position.set(x, geometry.levelY0 + level * geometry.levelPitch, z ?? geometry.bufferZ)
          transform.updateMatrix()
          bank.shuttles.setMatrixAt(aisle * geometry.levels + level, transform.matrix)
        }
      }
      for (const [index, lift] of geometry.lifts.entries()) {
        const y = bank.poses(liftMachineId(lift.aisle, lift.kind), world.t)
        if (y !== undefined) running++
        if (bank.time === world.t) continue
        transform.position.set(lift.x, y ?? geometry.tracks[0]?.path[0][1] ?? 0, lift.z)
        transform.updateMatrix()
        bank.lifts.setMatrixAt(index, transform.matrix)
      }
      if (bank.time !== world.t) {
        bank.shuttles.instanceMatrix.needsUpdate = true
        bank.lifts.instanceMatrix.needsUpdate = true
        bank.time = world.t
      }
    }
    return { stored, running }
  }

  return {
    group, apply,
    toteModels: new Map(banks.map(bank => [bank.id, () => toteShell(bank.geometry.tote)])),
    retint(next: Palette) {
      for (const [mat, token] of materials) mat.color.setHex(next[token])
    },
    dispose() {
      for (const node of group.children) if (node instanceof THREE.InstancedMesh) node.dispose()
      for (const geometry of geometries) geometry.dispose()
      for (const mat of materials.keys()) mat.dispose()
    },
  }
}
