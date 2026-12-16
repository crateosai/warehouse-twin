import * as THREE from 'three'
import type { LivePick } from '../contracts/live'
import type { MasterData } from '../contracts/replay'
import type { Palette } from './palette'

export interface LivePickFrame {
  picks: ReadonlyMap<string, LivePick>
  at: number
  selectedFace: string
  zone: string
  historical?: boolean
}

export function livePickFrameNeedsImmediatePaint(next: LivePickFrame, previous?: LivePickFrame): boolean {
  return next.selectedFace !== previous?.selectedFace || next.zone !== previous?.zone ||
    Boolean(next.historical) !== Boolean(previous?.historical) || Boolean(next.historical && next.picks !== previous?.picks)
}

const RECENT_MS = 30_000
const MAX_MARKERS = 192

export function buildLivePicks(locations: MasterData['locations']) {
  const geometry = new THREE.CylinderGeometry(0.38, 0.38, 1, 12)
  const material = new THREE.MeshBasicMaterial()
  const mesh = new THREE.InstancedMesh(geometry, material, MAX_MARKERS)
  const color = new THREE.Color()
  mesh.name = 'live-pick-markers'
  mesh.setColorAt(0, color)
  mesh.instanceColor?.setUsage(THREE.DynamicDrawUsage)
  mesh.count = 0
  mesh.frustumCulled = false
  mesh.instanceMatrix.setUsage(THREE.DynamicDrawUsage)
  const ids: string[] = []
  const pose = new THREE.Object3D()
  let styledFace = ''
  let selectedColor: Palette['selected'] | undefined
  let highlightColor: Palette['highlight'] | undefined

  function apply(frame: LivePickFrame, palette: Palette) {
    const selected = frame.picks.get(frame.selectedFace)
    const valid = (pick: LivePick) => {
      const location = locations[pick.location]
      return location && (!frame.zone || location.zone === frame.zone)
    }
    const pinned = selected && valid(selected) ? selected.location : ''
    const recent = [...frame.picks.values()]
      .filter(pick => pick !== selected && pick.receivedAt >= frame.at - RECENT_MS && valid(pick))
      .sort((a, b) => b.receivedAt - a.receivedAt)
      .slice(0, MAX_MARKERS - Number(!!pinned))
      .map(pick => pick.location)
      .sort()
    const nextIds = pinned ? [pinned, ...recent] : recent
    if (styledFace === pinned && selectedColor === palette.selected && highlightColor === palette.highlight &&
      ids.length === nextIds.length && ids.every((id, index) => id === nextIds[index])) return false

    styledFace = pinned
    selectedColor = palette.selected
    highlightColor = palette.highlight
    ids.length = 0
    for (const id of nextIds) {
      const location = locations[id]
      const isSelected = id === pinned
      const [x, y, z] = location.pos
      const height = isSelected ? 3 : 1.8
      pose.position.set(x, y + height / 2 + 0.06, z)
      pose.scale.set(isSelected ? 1.35 : 1, height, isSelected ? 1.35 : 1)
      pose.updateMatrix()
      mesh.setMatrixAt(ids.length, pose.matrix)
      mesh.setColorAt(ids.length, color.set(isSelected ? palette.selected : palette.highlight))
      ids.push(id)
    }
    mesh.count = ids.length
    mesh.instanceMatrix.needsUpdate = true
    if (mesh.instanceColor) mesh.instanceColor.needsUpdate = true
    mesh.computeBoundingSphere()
    return true
  }

  return {
    mesh,
    apply,
    locationAt: (index: number) => ids[index],
    dispose() {
      mesh.dispose()
      geometry.dispose()
      material.dispose()
    },
  }
}
