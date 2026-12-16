/**
 * Dressing — the fixtures that make a floor plan read as a building.
 *
 * Each kind of fixture is one small module that builds itself from the layout: structural
 * columns, dock equipment, the parapet along the walls. None of them is
 * operational — nothing drives to a column or waits at a dock light — which is why they
 * are here and not in the generator: they are what a photograph of the building would
 * show, derived from the same layout the operation ran in, so they can never stand where
 * the operation says something else does.
 *
 * The registry is the whole extension point. The scene builds whatever `DRESSING` lists;
 * adding a fixture is one module and one entry, and removing an entry removes that kind of
 * fixture and nothing else.
 */

import * as THREE from 'three'

import type { SiteLayout } from '../../config/layout'
import type { MasterData } from '../../contracts/replay'
import type { Palette } from '../palette'
import { columns } from './columns'
import { docks } from './docks'
import { parapet } from './parapet'

export interface DressingContext {
  layout: SiteLayout
  master: MasterData
  palette: Palette
}

export interface Dressing {
  group: THREE.Group
  retint: (palette: Palette) => void
  dispose: () => void
}

export interface DressingModule {
  id: string
  /** Whether the module's meshes cast the key light's shadow. */
  castsShadow: boolean
  build: (ctx: DressingContext) => Dressing
}

// No high-bay light fittings: they hang from a roof, and the roof is left off so the floor
// can be seen, so they floated as grey blocks in mid-air. The dark theme's pools of light
// on the floor (`floor.ts`) carry the lighting without anything to hang from.
export const DRESSING: DressingModule[] = [columns, docks, parapet]

/** Every listed module, as one group the scene adds, retints and disposes. */
export function buildDressing(ctx: DressingContext, modules: DressingModule[] = DRESSING): Dressing {
  const group = new THREE.Group()
  const built = modules.map((module) => {
    const part = module.build(ctx)
    part.group.name = `dressing:${module.id}`
    part.group.traverse((node) => {
      node.castShadow = module.castsShadow
      node.receiveShadow = true
    })
    group.add(part.group)
    return part
  })
  return {
    group,
    retint: (palette) => built.forEach((part) => part.retint(palette)),
    dispose: () => built.forEach((part) => part.dispose()),
  }
}

/** Instances of one box geometry, one per transform — the pattern every module uses. */
export function boxes(
  size: [number, number, number],
  material: THREE.Material,
  at: { x: number; y: number; z: number; sx?: number; sy?: number; sz?: number }[],
): THREE.InstancedMesh {
  const mesh = new THREE.InstancedMesh(new THREE.BoxGeometry(...size), material, Math.max(1, at.length))
  const o = new THREE.Object3D()
  at.forEach((p, i) => {
    o.position.set(p.x, p.y, p.z)
    o.scale.set(p.sx ?? 1, p.sy ?? 1, p.sz ?? 1)
    o.updateMatrix()
    mesh.setMatrixAt(i, o.matrix)
  })
  mesh.count = at.length
  mesh.instanceMatrix.needsUpdate = true
  return mesh
}

/** A dressing whose meshes share a few tinted materials; disposal frees them all. */
export function dressing(group: THREE.Group, tinted: { material: THREE.MeshStandardMaterial; token: keyof Palette }[]): Dressing {
  return {
    group,
    retint: (palette) => tinted.forEach(({ material, token }) => material.color.setHex(palette[token])),
    dispose: () => {
      group.traverse((node) => {
        const mesh = node as THREE.Mesh
        if (mesh.isMesh) mesh.geometry.dispose()
      })
      tinted.forEach(({ material }) => material.dispose())
    },
  }
}
