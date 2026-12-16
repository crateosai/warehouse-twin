/**
 * Camera rig — orbit controls plus tweened preset views.
 *
 * Presets tween rather than cut so the viewer keeps their bearings; a cut across a
 * 180 m building loses people. The tween is driven from absolute wall time, matching the
 * way actor motion is sampled, so it behaves the same at any frame rate.
 */

import * as THREE from 'three'
import { OrbitControls } from 'three/addons/controls/OrbitControls.js'

import type { CameraPreset } from '../config/facility'
import type { SiteLayout } from '../config/layout'

const TWEEN_MS = 900

export interface CameraRig {
  /** The building this rig frames: its views, zone anchors and size. */
  layout: SiteLayout
  camera: THREE.PerspectiveCamera
  controls: OrbitControls
  focus: (presetId: CameraPreset['id']) => void
  focusOn: (x: number, z: number, distance?: number) => void
  follow: (x: number, z: number) => void
  applyCamera: (position: [number, number, number], target: [number, number, number]) => void
  /** True while a preset tween is in flight, or damping is still settling the controls. */
  isMoving: () => boolean
  update: (nowMs: number) => void
  resize: (width: number, height: number) => void
  dispose: () => void
}

function easeInOut(u: number): number {
  return u < 0.5 ? 2 * u * u : 1 - Math.pow(-2 * u + 2, 2) / 2
}

/** Scratch, so following allocates nothing per frame. */
const FOLLOW_TARGET = new THREE.Vector3()
const FOLLOW_FROM = new THREE.Vector3()

export function createCameraRig(canvas: HTMLCanvasElement, width: number, height: number, layout: SiteLayout): CameraRig {
  const CAMERA_PRESETS = layout.cameras
  const FLOOR_CENTER = layout.floorCenter
  const span = Math.max(layout.size[0], layout.size[2])
  const camera = new THREE.PerspectiveCamera(45, width / height, 0.5, Math.max(2000, span * 4))
  const overview = CAMERA_PRESETS[0]
  camera.position.set(...overview.position)

  const controls = new OrbitControls(camera, canvas)
  controls.enableDamping = true
  controls.dampingFactor = 0.08
  controls.target.set(...overview.target)
  // Keep the camera above the slab: orbiting under the floor is disorienting and shows
  // the building's underside.
  controls.maxPolarAngle = Math.PI / 2 - 0.05
  controls.minDistance = layout.outbound ? 4 : 12
  controls.maxDistance = Math.max(420, span * 1.6)
  controls.update()

  let tween:
    | {
        fromPos: THREE.Vector3
        toPos: THREE.Vector3
        fromTarget: THREE.Vector3
        toTarget: THREE.Vector3
        startMs: number
      }
    | undefined

  const focus = (presetId: CameraPreset['id']) => {
    const preset = CAMERA_PRESETS.find((p) => p.id === presetId)
    if (!preset) return
    tween = {
      fromPos: camera.position.clone(),
      toPos: new THREE.Vector3(...preset.position),
      fromTarget: controls.target.clone(),
      toTarget: new THREE.Vector3(...preset.target),
      startMs: performance.now(),
    }
  }

  /**
   * Tween to an arbitrary point on the floor, for the issue tour.
   *
   * The approach angle is fixed rather than preserved from wherever the camera happened
   * to be: a tour that keeps the viewer's current angle arrives at each finding from a
   * different direction, and the sequence reads as drifting rather than as a survey.
   */
  const focusOn = (x: number, z: number, distance = 46) => {
    const target = new THREE.Vector3(x, 1.5, z)
    tween = {
      fromPos: camera.position.clone(),
      toPos: new THREE.Vector3(x + distance * 0.55, distance * 0.72, z + distance * 0.75),
      fromTarget: controls.target.clone(),
      toTarget: target,
      startMs: performance.now(),
    }
  }

  /**
   * Adopt a camera position wholesale — used by the follower viewport in a comparison.
   *
   * Setting `camera.position` alone does not work here. `controls.update()` runs on the
   * next line of the frame and recomputes position from the controls' *own* internal
   * spherical state, including damped residue from this viewport's last drag, so the
   * assignment is partly discarded every frame and the follower lags and stutters behind
   * the pane being driven.
   *
   * Clearing damping for the one update makes the adoption exact, and any preset tween in
   * flight is cancelled: something else is driving this camera now, and two things
   * animating one camera is the stutter in a different form.
   */
  const applyCamera = (
    position: [number, number, number],
    target: [number, number, number],
  ) => {
    tween = undefined
    adopted = true
    camera.position.set(...position)
    controls.target.set(...target)
    const damping = controls.enableDamping
    controls.enableDamping = false
    controls.update()
    controls.enableDamping = damping
  }

  /**
   * Track a moving point, keeping whatever angle and distance the viewer has chosen.
   *
   * The offset from target to camera is preserved rather than recomputed, so following is
   * something you can orbit *during*: drag to swing around the picker and the new angle
   * sticks as they carry on walking. A follow that reimposed its own angle would fight
   * every attempt to look at what the person is actually doing.
   *
   * The target eases rather than snapping. A warehouse actor changes direction sharply at
   * every aisle head, and a camera locked rigidly to one is unwatchable.
   */
  const follow = (x: number, z: number) => {
    // Yield to a tween rather than cancelling it. Selecting someone fires an intro zoom
    // and then follows every frame; clearing the tween here killed that zoom on its first
    // frame, so following worked and the camera never actually closed in — it just eased
    // its target across the building from wherever it happened to be.
    if (tween) return
    const offset = camera.position.clone().sub(controls.target)
    FOLLOW_TARGET.set(x, 1.2, z)
    FOLLOW_FROM.copy(controls.target)
    controls.target.lerpVectors(FOLLOW_FROM, FOLLOW_TARGET, 0.14)
    camera.position.copy(controls.target).add(offset)
    controls.update()
  }

  // Damping keeps nudging the camera for a few frames after the user lets go, so the
  // scene has to keep drawing until it settles — otherwise a paused twin freezes
  // mid-glide and the motion looks broken rather than smooth.
  let settling = false
  // A pose adopted from outside (the comparison follower, the tower's flight) has to be
  // drawn once even when nothing else is moving. Consumed by the next `isMoving` read.
  let adopted = false

  const update = (nowMs: number) => {
    if (tween) {
      const u = Math.min(1, (nowMs - tween.startMs) / TWEEN_MS)
      const eased = easeInOut(u)
      camera.position.lerpVectors(tween.fromPos, tween.toPos, eased)
      controls.target.lerpVectors(tween.fromTarget, tween.toTarget, eased)
      if (u >= 1) tween = undefined
    }
    settling = controls.update()
  }

  const isMoving = () => {
    const moving = tween !== undefined || settling || adopted
    adopted = false
    return moving
  }

  const resize = (w: number, h: number) => {
    camera.aspect = w / h
    camera.updateProjectionMatrix()
  }

  const dispose = () => {
    controls.dispose()
  }

  // A sane starting look at the whole floor.
  controls.target.set(...FLOOR_CENTER)

  return { layout, camera, controls, focus, focusOn, follow, applyCamera, isMoving, update, resize, dispose }
}
