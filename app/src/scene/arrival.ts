/** Site-scale arrival: a footprint roof and identity, derived from the displayed layout. */
import * as THREE from 'three'
import type { SiteLayout } from '../config/layout'
import type { Palette } from './palette'

import { roofOpacity } from './presentation'

export function buildArrival(layout: SiteLayout, name: string, palette: Palette) {
  const group = new THREE.Group()
  group.name = 'site-arrival'
  const shape = new THREE.Shape()
  layout.outline.forEach(([x, z], i) => i ? shape.lineTo(x, -z) : shape.moveTo(x, -z))
  shape.closePath()
  const geometry = new THREE.ShapeGeometry(shape)
  geometry.rotateX(-Math.PI / 2)
  const material = new THREE.MeshStandardMaterial({ color: palette.envelope, roughness: 0.74, metalness: 0.15, transparent: true, opacity: 0, depthWrite: false, side: THREE.DoubleSide })
  const roof = new THREE.Mesh(geometry, material)
  roof.position.y = Math.max(6, layout.size[1])
  group.add(roof)
  const shell = new THREE.Group()
  const shellGeometries: THREE.BufferGeometry[] = []
  for (let i = 0; i < layout.outline.length; i++) {
    const a = layout.outline[i], b = layout.outline[(i + 1) % layout.outline.length]
    const length = Math.hypot(b[0] - a[0], b[1] - a[1])
    if (!length) continue
    const wallGeometry = new THREE.BoxGeometry(length, Math.max(0.1, roof.position.y - 5.5), 0.3)
    shellGeometries.push(wallGeometry)
    const wall = new THREE.Mesh(wallGeometry, material)
    wall.position.set((a[0] + b[0]) / 2, (roof.position.y + 5.5) / 2, (a[1] + b[1]) / 2)
    wall.rotation.y = -Math.atan2(b[1] - a[1], b[0] - a[0])
    shell.add(wall)
  }
  group.add(shell)
  // Identity text uses a texture, not HTML; it stays attached to the building in perspective.
  const canvas = document.createElement('canvas')
  canvas.width = 1024; canvas.height = 128
  const texture = new THREE.CanvasTexture(canvas)
  texture.colorSpace = THREE.SRGBColorSpace
  const signMaterial = new THREE.MeshBasicMaterial({ map: texture, transparent: true, side: THREE.DoubleSide })
  const signGeometry = new THREE.PlaneGeometry(Math.min(38, layout.size[0] * 0.4), 4.75)
  const sign = new THREE.Mesh(signGeometry, signMaterial)
  sign.position.set(layout.floorCenter[0], roof.position.y * 0.65, -0.65)
  sign.rotation.y = Math.PI
  group.add(sign)
  const paint = (p: Palette) => {
    material.color.setHex(p.envelope)
    const ctx = canvas.getContext('2d')!
    ctx.clearRect(0, 0, 1024, 128)
    ctx.fillStyle = `#${p.envelope.toString(16).padStart(6, '0')}`; ctx.fillRect(0, 0, 1024, 128)
    ctx.fillStyle = `#${p.coast.toString(16).padStart(6, '0')}`
    ctx.font = '600 42px sans-serif'; ctx.textAlign = 'center'; ctx.textBaseline = 'middle'
    ctx.fillText(name, 512, 64, 960); texture.needsUpdate = true
  }
  paint(palette)
  group.visible = !layout.schematic
  const center = new THREE.Vector3(...layout.floorCenter)
  return {
    group,
    update(camera: THREE.Camera) {
      material.opacity = roofOpacity(camera.position.distanceTo(center), Math.max(layout.size[0], layout.size[2]))
      roof.visible = material.opacity > 0.01
      shell.visible = roof.visible
      sign.visible = material.opacity > 0.1
    },
    retint: paint,
    dispose() { shellGeometries.forEach((g) => g.dispose()); geometry.dispose(); material.dispose(); texture.dispose(); signGeometry.dispose(); signMaterial.dispose() },
  }
}
