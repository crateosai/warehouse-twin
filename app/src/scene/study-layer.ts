import * as THREE from 'three'
import type { Dataset } from '../contracts/replay'
import type { StudyRun } from '../runtime/studies/definition'

export function studyLayer(scene: THREE.Scene, host: HTMLElement | null, dataset?: Dataset) {
  const noop = () => {}
  const shapes = { box: new THREE.BoxGeometry(), cylinder: new THREE.CylinderGeometry(0.5, 0.5, 1, 32) }
  const materials = new Map<number, THREE.MeshStandardMaterial>()
  const meshes: THREE.Mesh[] = []
  const labels = new Map<string, HTMLDivElement>()
  const point = new THREE.Vector3()
  let current: StudyRun | undefined
  let time = NaN
  function clear() {
    for (const label of labels.values()) label.remove()
    labels.clear()
    for (const mesh of meshes) scene.remove(mesh)
    meshes.length = 0
    for (const material of materials.values()) material.dispose()
    materials.clear()
  }
  return {
    changed: (run?: StudyRun) => run !== current,
    update(run: StudyRun | undefined, t: number, camera: THREE.Camera) {
      if (current !== run) {
        clear()
        current = run
        time = NaN
      }
      if (!run || !dataset || !host) return
      if (time !== t) {
        time = t
        let count = 0
        const visible = new Set<string>()
        for (const marker of run.at(t, run.overlay).markers) {
          const pos = dataset.master.locations[marker.id]?.pos
          if (!pos) continue
          visible.add(marker.id)
          let label = labels.get(marker.id)
          if (!label) {
            label = document.createElement('div')
            label.className =
              'absolute -translate-x-1/2 rounded-md border border-border bg-card px-2 py-1 text-xs text-foreground shadow-md'
            label.dataset.studyLocation = marker.id
            host.appendChild(label)
            labels.set(marker.id, label)
          }
          const text = marker.id + ' · ' + marker.text
          if (label.textContent !== text) label.textContent = text
          label.dataset.height = String(marker.height ?? 2.5)
          for (const part of marker.parts ?? []) {
            let material = materials.get(part.color)
            if (!material) {
              material = new THREE.MeshStandardMaterial({ color: part.color })
              materials.set(part.color, material)
            }
            const geometry = shapes[part.shape ?? 'box']
            let mesh = meshes[count++]
            if (!mesh) {
              mesh = new THREE.Mesh(geometry, material)
              scene.add(mesh)
              meshes.push(mesh)
            }
            if (part === marker.parts?.[0] && !label.dataset.rendered) {
              const anchor = label
              mesh.onAfterRender = () => {
                anchor.dataset.rendered = 'true'
                mesh.onAfterRender = noop
              }
            } else mesh.onAfterRender = noop
            mesh.geometry = geometry
            mesh.rotation.y = part.yaw ?? 0
            mesh.material = material
            mesh.scale.set(...part.size)
            mesh.position.set(...pos).add(point.set(...part.offset))
            mesh.visible = true
          }
        }
        for (let i = count; i < meshes.length; i++) meshes[i].visible = false
        for (const [id, label] of labels)
          if (!visible.has(id)) {
            label.remove()
            labels.delete(id)
          }
      }
      for (const [id, label] of labels) {
        point.set(...dataset.master.locations[id].pos)
        point.y += Number(label.dataset.height)
        point.project(camera)
        label.hidden = Math.abs(point.z) > 1
        label.style.left = (point.x + 1) * 50 + '%'
        label.style.top = (1 - point.y) * 50 + '%'
      }
    },
    dispose() {
      clear()
      Object.values(shapes).forEach((shape) => shape.dispose())
    },
  }
}
