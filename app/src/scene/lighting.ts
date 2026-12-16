/**
 * Lighting — how the building is lit, as one module the scene composes.
 *
 * It used to be three lights and nothing else: no tone mapping, no environment, no
 * shadows, no ambient occlusion. Every box was lit the same whatever stood next to it, so
 * a rack run read as a row of cut-outs and a forklift floated a hand's breadth off the
 * floor. What this adds is what a photograph of a building has and a flat render does not:
 *
 *   - an environment (a neutral studio room through PMREM), so metal and painted steel have
 *     something to reflect and no face goes flat grey;
 *   - one shadow-casting key light, its shadow camera fitted to the building's own outline,
 *     so a larger site keeps the same shadow resolution per metre;
 *   - ground-truth ambient occlusion (GTAO), the contact darkening under pallets, inside
 *     rack bays and along the foot of every wall;
 *   - neutral tone mapping in the output pass, which leaves the palette's colours where they
 *     are below the highlights and only rolls off what would clip.
 *
 * Everything is on by default and each part can be turned off (`?lighting=basic` drops the
 * post-processing and shadows), because SwiftShader and small GPUs pay for every pass. The
 * background and fog go through the same output pass as everything else, so the fogged far
 * view still matches the globe's sky at the descent seam.
 */

import * as THREE from 'three'

import { RoomEnvironment } from 'three/addons/environments/RoomEnvironment.js'
import { EffectComposer } from 'three/addons/postprocessing/EffectComposer.js'
import { GTAOPass } from 'three/addons/postprocessing/GTAOPass.js'
import { OutputPass } from 'three/addons/postprocessing/OutputPass.js'
import { RenderPass } from 'three/addons/postprocessing/RenderPass.js'
import { outlineBounds, type SiteLayout } from '../config/layout'
import type { Palette } from './palette'

export interface LightingOptions {
  /** The key light casts shadows. */
  shadows: boolean
  /** Ambient occlusion pass. */
  ao: boolean
  /** Environment reflections. */
  environment: boolean
  /** Draw directly to the canvas when the effects pipeline is too costly. */
  direct?: boolean
}

export interface Lighting {
  render: (camera: THREE.Camera) => void
  resize: (width: number, height: number) => void
  retint: (palette: Palette) => void
  dispose: () => void
}

/** Where the key light comes from: high in the south-east, as it always did. */
const KEY_FROM = new THREE.Vector3(120, 180, -60).normalize()

/** Options from the page URL: `?lighting=basic` for the flat, cheap render. */
export function lightingOptionsFromUrl(): LightingOptions {
  const mode = typeof window === 'undefined' ? null : new URLSearchParams(window.location.search).get('lighting')
  const basic = mode === 'basic'
  return { shadows: !basic, ao: !basic && mode !== 'noao', environment: !basic }
}

export function buildLighting(
  renderer: THREE.WebGLRenderer,
  scene: THREE.Scene,
  layout: SiteLayout,
  palette: Palette,
  options: LightingOptions,
): Lighting {
  // -- lights ------------------------------------------------------------------------------
  // A white sky over a ground-tinted bounce, one key from the south-east and a weaker fill
  // from the north-west, so no face of a box is ever black. The environment carries some of
  // what the hemisphere used to, so it steps down when there is one.
  const hemi = new THREE.HemisphereLight(0xffffff, palette.ground, options.environment ? 0.55 : 1.0)
  const key = new THREE.DirectionalLight(0xffffff, options.shadows ? 1.9 : 1.5)
  const fill = new THREE.DirectionalLight(0xffffff, 0.4)
  const bounds = outlineBounds(layout)
  const yardZ = layout.yard?.z[0] ?? bounds.z0
  const centre = new THREE.Vector3((bounds.x0 + bounds.x1) / 2, 0, (yardZ + bounds.z1) / 2)
  const reach = Math.hypot(bounds.x1 - bounds.x0, bounds.z1 - yardZ) / 2 + 12
  key.position.copy(centre).addScaledVector(KEY_FROM, reach * 2.5)
  key.target.position.copy(centre)
  fill.position.set(centre.x - 80, 90, centre.z + 160)
  scene.add(hemi, key, key.target, fill)

  if (options.shadows) {
    renderer.shadowMap.enabled = true
    renderer.shadowMap.type = THREE.PCFShadowMap
    key.castShadow = true
    // The shadow camera covers the building and its yard and nothing else: fitted to the
    // outline, so a site half as big again keeps the same shadow detail per metre.
    const cam = key.shadow.camera
    cam.left = -reach
    cam.right = reach
    cam.top = reach
    cam.bottom = -reach
    cam.near = 1
    cam.far = reach * 5
    cam.updateProjectionMatrix()
    key.shadow.mapSize.set(2048, 2048)
    key.shadow.bias = -0.0004
    key.shadow.normalBias = 0.04
    key.shadow.radius = 3
  }

  // -- environment -------------------------------------------------------------------------
  let envTarget: THREE.WebGLRenderTarget | null = null
  if (options.environment) {
    const pmrem = new THREE.PMREMGenerator(renderer)
    const room = new RoomEnvironment()
    envTarget = pmrem.fromScene(room, 0.04)
    scene.environment = envTarget.texture
    scene.environmentIntensity = 0.45
    room.dispose()
    pmrem.dispose()
  }

  // -- output ------------------------------------------------------------------------------
  // Always through a composer: the output pass tone-maps the background and the fog with
  // everything else, so the seam into the globe cannot shift colour when a pass is added.
  renderer.toneMapping = THREE.NeutralToneMapping
  renderer.toneMappingExposure = 1.0
  if (options.direct) {
    return {
      render: (camera) => renderer.render(scene, camera),
      resize: () => {},
      retint: (next) => { hemi.groundColor.setHex(next.ground) },
      dispose: () => { scene.environment = null },
    }
  }
  const size = { width: renderer.domElement.width, height: renderer.domElement.height }
  const target = new THREE.WebGLRenderTarget(size.width, size.height, { type: THREE.HalfFloatType, samples: 2 })
  const composer = new EffectComposer(renderer, target)
  const placeholder = new THREE.PerspectiveCamera()
  const renderPass = new RenderPass(scene, placeholder)
  composer.addPass(renderPass)
  let ao: GTAOPass | null = null
  if (options.ao) {
    ao = new GTAOPass(scene, placeholder, size.width, size.height)
    // Radius in metres: a pallet's depth, so a rack bay darkens inside and the floor darkens
    // under a machine without the whole aisle turning grey.
    ao.updateGtaoMaterial({ radius: 1.6, distanceExponent: 1.4, thickness: 3, scale: 1.1, samples: 8 })
    ao.updatePdMaterial({ lumaPhi: 10, depthPhi: 2, normalPhi: 3, radius: 6, rings: 2, samples: 8 })
    ao.blendIntensity = 0.85
    composer.addPass(ao)
  }
  composer.addPass(new OutputPass())

  let lastCamera: THREE.Camera = placeholder
  const render = (camera: THREE.Camera) => {
    if (camera !== lastCamera) {
      renderPass.camera = camera
      if (ao) ao.camera = camera
      lastCamera = camera
    }
    composer.render()
  }

  return {
    render,
    resize: (width, height) => {
      composer.setSize(width, height)
    },
    retint: (next) => {
      hemi.groundColor.setHex(next.ground)
    },
    dispose: () => {
      composer.dispose()
      target.dispose()
      envTarget?.dispose()
      scene.environment = null
    },
  }
}

/**
 * Which meshes cast and receive the key light's shadow. Fixed geometry and actors cast;
 * the ground and slab receive. The painted floor is unlit, so it shows the slab's shadow
 * through its transparent paint rather than taking one of its own.
 */
export function shadowRoles(group: THREE.Object3D, cast: boolean, receive: boolean): void {
  group.traverse((node) => {
    node.castShadow = cast
    node.receiveShadow = receive
  })
}
