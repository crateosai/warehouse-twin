/**
 * The canvas — mounts the renderer and drives it from engine frames.
 *
 * This is the only React component in `scene/`, and it holds no React state for anything
 * that changes per frame. It subscribes to the engine, reads `WorldState`, and writes
 * instance matrices; React re-renders only when the dataset, palette or selection change.
 * That is what keeps 240x playback off the React render path.
 */

import { useEffect, useRef } from 'react'
import { studyLayer } from './study-layer'
import * as THREE from 'three'

import { layoutOf } from '../config/layout'
import { engine, twinStore } from '../store'
import { followAnchor } from '../ui/followAnchor'
import { lastEventIndexAtOrBefore, type LoadedDataset } from '../runtime/load'
import type { WorldState } from '../contracts/replay'
import type { FacilityDocument } from '../contracts/warehouse'
import { buildActors, type ActorParts } from './actors'
import type { ActorModels } from './models'
import { buildBuilding, setDoorOccupied, type BuildingParts } from './building'
import { createCameraRig, type CameraRig } from './camera'
import { previewPalette, resolvePalette, watchPalette, type Palette } from './palette'
import { routeOf } from '../runtime/route'
import { buildPickPath, type PickPathParts } from './pickPath'
import { buildRacking, type RackingParts } from './racking'
import { buildFieldSurface } from './fieldSurface'
import { buildFloor } from './floor'
import { buildDifferences } from './differences'
import { buildArrival } from './arrival'
import { buildDressing } from './dressing'
import { buildLighting, lightingOptionsFromUrl, shadowRoles } from './lighting'
import { buildLiveComposition } from './liveComposition'
import { buildLivePicks, livePickFrameNeedsImmediatePaint, type LivePickFrame } from './livePicks'
import { buildShuttleScene } from './shuttle-storage'
import { isGeneratedBuilding } from '../config/traits'
import { facilityFogRange, presenceIsTaskObserved } from './scale'
import {
  OVERLAY_FOR_FINDING,
  congestionByFace,
  congestionReferenceByFace,
  fieldPeak,
  inferredAisleDensity,
  MEANINGFUL_PEAK,
  OPERATING_WINDOW_MS,
  pickDensityByFace,
  withFloor,
  fieldSpec,
  splat,
  trafficAt,
  trafficGrid,
  type OverlayMode,
  type TrafficGrid,
} from '../runtime/overlays'

interface SceneViewProps {
  onPreview?: (canvas: HTMLCanvasElement, theme: 'light' | 'dark') => void
  study?: import('../runtime/studies/definition').StudyRun
  comparisonWorld?: () => WorldState | undefined
  fidelity?: 'balanced' | 'simple'
  cameraMemory?: { current: { position: [number, number, number]; target: [number, number, number] } | null }
  onUnavailable?: (reason: 'webgl' | 'context-lost' | 'slow') => void
  autoFallback?: boolean
  /**
   * Which engine drives this viewport. Defaults to the app's single engine; a comparison
   * passes a second one so two buildings can run the same day side by side. The component
   * never reached for the global directly for any other reason, so this is the whole
   * change needed to make it instanceable.
   */
  source?: typeof engine
  /**
   * The camera rig, once it exists. A layer that flies this camera from outside — the
   * tower's descent from orbit — drives it through `applyCamera` per frame; nothing else
   * about the view changes, and the rig is the whole of what it needs.
   */
  onRig?: (rig: CameraRig | null) => void
  /**
   * Makes the zone labels buttons. The tower passes its `fly_to` zone, so a click takes the
   * same flight the breadcrumb and the voice do; without it the labels stay inert.
   */
  onZone?: (code: string) => void
}

const LIVE_MARKER_INTERVAL_MS = 1_000

type SceneInput = {
  dataset: LoadedDataset
  models: ActorModels
  facility?: never
  liveFrame?: never
  fixtures?: never
  onPickFace?: never
} | {
  dataset?: never
  models?: never
  facility: FacilityDocument
  liveFrame: LivePickFrame
  fixtures?: ActorModels['fixtures']
  onPickFace: (face: string) => void
}

/** How coarsely the congestion fold is recomputed as the playhead moves. */
/** Scratch for projecting the follow card's anchor, so it allocates nothing. */
const FOLLOW_LABEL = new THREE.Vector3()

const CONGESTION_BUCKET_MS = 60_000

/** How long the terrain takes to rise when an overlay is switched on. */
const REVEAL_MS = 900

/**
 * How close the camera pulls in when you pick someone to follow, metres.
 *
 * 26 put the camera inside the racking: a 4 m aisle between 7 m of pallets fills the frame
 * with cardboard and the person you are following is somewhere behind it. Far enough out
 * to see them *and* the aisle they are working, which is the point of following someone.
 */
const FOLLOW_DISTANCE = 44

export function SceneView({ onPreview, study, comparisonWorld, dataset, models, facility, liveFrame, fixtures, onPickFace, source, onRig, onZone, onUnavailable, autoFallback = false, fidelity = 'balanced', cameraMemory }: SceneViewProps & SceneInput) {
  const studyRef = useRef(study)
  studyRef.current = study
  const comparisonRef = useRef(comparisonWorld)
  comparisonRef.current = comparisonWorld
  const liveFrameRef = useRef(liveFrame)
  liveFrameRef.current = liveFrame
  const onPickFaceRef = useRef(onPickFace)
  onPickFaceRef.current = onPickFace
  const view = source ?? engine
  const hostRef = useRef<HTMLDivElement | null>(null)
  const labelsRef = useRef<HTMLDivElement | null>(null)

  useEffect(() => {
    const host = hostRef.current
    if (!host) return

    let palette: Palette = resolvePalette()
    const warehouse = facility ?? dataset
    if (!warehouse) return
    const { master, meta } = warehouse
    const layout = layoutOf(warehouse)

    const params = new URLSearchParams(window.location.search)
    const renderMetrics = params.get('renderMetrics') === '1'
    let renderer: THREE.WebGLRenderer
    try {
      renderer = new THREE.WebGLRenderer({
        antialias: fidelity === 'balanced',
        alpha: false,
        preserveDrawingBuffer: renderMetrics && params.get('captureFrames') === '1',
      })
    } catch {
      onUnavailable?.('webgl')
      return
    }
    const onContextLost = (event: Event) => {
      event.preventDefault()
      onUnavailable?.('context-lost')
    }
    renderer.domElement.addEventListener('webglcontextlost', onContextLost)
    // A 1440px marketing viewport at 2x renders over five million pixels per pass.
    // Cap the backing store once for everyone; CSS size and camera framing stay the same.
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, fidelity === 'simple' ? 1 : 2))
    const width = host.clientWidth || 1
    const height = host.clientHeight || 1
    renderer.setSize(width, height)
    host.appendChild(renderer.domElement)
    renderer.domElement.dataset.warehouseScene = '3d'
    renderer.domElement.setAttribute('aria-label', '3D warehouse')
    renderer.domElement.style.display = 'block'
    renderer.domElement.style.touchAction = 'none'
    renderer.domElement.style.userSelect = 'none'
    // OrbitControls handles pointer movement, but a canvas drag can still start the
    // browser's text selection when the pointer passes over the surrounding UI.
    const preventCanvasSelection = (event: PointerEvent) => event.preventDefault()
    renderer.domElement.addEventListener('pointerdown', preventCanvasSelection)

    const scene = new THREE.Scene()
    scene.background = new THREE.Color(palette.sky)
    const [fogNear, fogFar] = facilityFogRange(
      master.facility.size,
      !isGeneratedBuilding(meta),
    )
    scene.fog = new THREE.Fog(palette.fog, fogNear, fogFar)

    // Lights, environment, shadows, ambient occlusion and the output pass. The
    // sky light is white rather than the palette's sky: on a dark theme that is nearly black,
    // and every face turned from the key went to the background colour.
    const lighting = buildLighting(renderer, scene, layout, palette, fidelity === 'simple'
      ? { shadows: false, ao: false, environment: false, direct: true }
      : lightingOptionsFromUrl())
    lighting.resize(width, height)

    const rig: CameraRig = createCameraRig(renderer.domElement, width, height, layout)
    if (cameraMemory?.current) rig.applyCamera(cameraMemory.current.position, cameraMemory.current.target)
    else if (dataset) rig.focus(twinStore.getState().cameraPreset)
    else if (layout.cameras.some(camera => camera.id === 'overview')) rig.focus('overview')
    const building: BuildingParts = buildBuilding(layout, palette)
    if (renderMetrics) {
      renderer.domElement.dataset.equipmentBatches = String(building.group.children.filter(node => node.name.startsWith('equipment-batch:')).length)
    }
    const racking: RackingParts = buildRacking(layout, master, palette, meta.grounding?.inventory)
    const shuttle = buildShuttleScene(layout.components?.values() ?? [], master, palette, dataset?.events)
    const actors: ActorParts | undefined = models && buildActors(
      palette,
      models,
      master,
      presenceIsTaskObserved(meta),
      meta.params?.mast?.levelHeightM,
      shuttle?.toteModels,
    )
    // The route of whoever is pinned, drawn on the floor.
    const pickPath: PickPathParts = buildPickPath(palette)
    const surface = buildFieldSurface()
    const floor = buildFloor(layout, master, palette)
    scene.add(building.group, floor.group, racking.group)
    if (actors) scene.add(actors.group)
    scene.add(pickPath.group, surface.group)
    const livePicks = facility && buildLivePicks(master.locations)
    const liveComposition = livePicks && fidelity === 'simple' && renderer.extensions.has('EXT_color_buffer_float')
      ? buildLiveComposition(renderer, scene, livePicks.mesh)
      : undefined
    if (livePicks && !liveComposition) scene.add(livePicks.mesh)
    if (shuttle) scene.add(shuttle.group)
    for (const placement of layout.models ?? []) {
      const model = (fixtures ?? models?.fixtures)?.get(placement.model)?.clone()
      if (!model) continue
      model.name = placement.id
      model.position.set(...placement.position)
      model.rotation.y = THREE.MathUtils.degToRad(placement.yawDegrees ?? 0)
      scene.add(model)
    }
    const dressing = buildDressing({ layout, master, palette })
    scene.add(dressing.group)
    const arrival = buildArrival(layout, master.facility.name, palette)
    scene.add(arrival.group)
    const differences = buildDifferences(4096, palette.highlight)
    scene.add(differences.mesh)
    shadowRoles(building.group, true, true)
    shadowRoles(racking.group, true, true)
    if (actors) shadowRoles(actors.group, true, false)

    // -- zone labels: HTML over the canvas so text stays crisp --------------

    const labelHost = labelsRef.current
    const generated = isGeneratedBuilding(meta)
    const labelNodes = layout.zoneAnchors.map((anchor) => {
      // Any other building's chips name its own zones, which no flight knows how to reach.
      const code = generated ? anchor.code : undefined
      const clickable = !!(onZone && code)
      const node = document.createElement(clickable ? 'button' : 'div')
      node.textContent = anchor.label
      // The same tab the globe names its DCs with: one labelling language from orbit to floor.
      node.className =
        (clickable ? 'pointer-events-auto cursor-pointer hover:bg-muted ' : 'pointer-events-none ') +
        'absolute -translate-x-1/2 -translate-y-1/2 whitespace-nowrap rounded-[3px] ' +
        'bg-card px-1.5 py-[3px] text-[10px] font-semibold uppercase leading-none tracking-[0.1em] ' +
        'text-foreground shadow-md ring-1 ring-border'
      if (clickable) {
        ;(node as HTMLButtonElement).type = 'button'
        node.addEventListener('click', () => onZone!(code!))
      }
      labelHost?.appendChild(node)
      return { node, position: new THREE.Vector3(...anchor.pos) }
    })

    // -- picking ------------------------------------------------------------------------

    const raycaster = new THREE.Raycaster()
    const pointer = new THREE.Vector2()
    let pointerInside = false
    // This viewport started the current camera move. It keeps driving until the camera settles,
    // so the damped glide after release, or a drag that ends outside it, still reaches the other.
    let driving = false
    const startDriving = () => { driving = true }
    let lastPointerMoveMs = 0

    const pickAt = (clientX: number, clientY: number): string | undefined => {
      const rect = renderer.domElement.getBoundingClientRect()
      pointer.x = ((clientX - rect.left) / rect.width) * 2 - 1
      pointer.y = -((clientY - rect.top) / rect.height) * 2 + 1
      raycaster.setFromCamera(pointer, rig.camera)
      if (livePicks) {
        const hit = raycaster.intersectObject(livePicks.mesh, false)[0]
        return hit?.instanceId === undefined ? undefined : livePicks.locationAt(hit.instanceId)
      }
      if (!actors?.group.visible) return
      const hits = raycaster.intersectObjects(actors.pickTargets, false)
      for (const hit of hits) {
        const instanceId = hit.instanceId
        if (instanceId === undefined) continue
        const actorId = actors.actorAt(hit.object as THREE.InstancedMesh, instanceId)
        if (actorId) return actorId
      }
      return undefined
    }

    const onPointerMove = (event: PointerEvent) => {
      pointerInside = true
      // Raycasting every mouse move is wasted work at 60 Hz; ~20 Hz is imperceptible.
      const now = performance.now()
      if (now - lastPointerMoveMs < 50) return
      lastPointerMoveMs = now
      const actorId = pickAt(event.clientX, event.clientY)
      if (livePicks) {
        renderer.domElement.style.cursor = actorId ? 'pointer' : 'grab'
        return
      }
      const { hoveredActorId, hover } = twinStore.getState()
      if (actorId !== hoveredActorId) hover(actorId ?? null)
      renderer.domElement.style.cursor = actorId ? 'pointer' : 'grab'
    }

    const onPointerLeave = () => {
      pointerInside = false
      if (dataset) twinStore.getState().hover(null)
    }

    const onClick = (event: MouseEvent) => {
      const actorId = pickAt(event.clientX, event.clientY)
      if (livePicks) {
        if (actorId) onPickFaceRef.current?.(actorId)
        return
      }
      // Clicking empty floor clears the pin, which is what people expect.
      twinStore.getState().select(actorId ?? null)
    }

    renderer.domElement.addEventListener('pointermove', onPointerMove)
    renderer.domElement.addEventListener('pointerdown', startDriving)
    renderer.domElement.addEventListener('wheel', startDriving, { passive: true })
    renderer.domElement.addEventListener('pointerleave', onPointerLeave)
    renderer.domElement.addEventListener('click', onClick)

    // -- render loop --------------------------------------------------------------------

    let disposed = false
    let sampleStart = 0
    let sampledFrames = 0
    let graceUntil = performance.now() + 5_000
    let needsRender = true
    let rigPublished = false
    let lastCameraNonce = twinStore.getState().cameraNonce
    let lastComparison = comparisonRef.current
    let lastSyncNonce = twinStore.getState().cameraSync?.nonce ?? 0

    // Polled per frame rather than driven by a controls event: the vendored OrbitControls
    // exposes no event API, and the render loop is already running whenever the camera can
    // be moving.
    //
    // Only the viewport driving the move broadcasts. Without that gate every rig would
    // publish the position it had just been told to adopt, and the two would chase each
    // other a frame apart forever.
    let lastBroadcast = ''
    const broadcastCamera = () => {
      if (!driving) return
      const { x, y, z } = rig.camera.position
      const t = rig.controls.target
      // Compared at full precision, not rounded: at two decimals a slow orbit produced
      // changes too small to publish, and the follower advanced in visible steps between
      // them rather than tracking continuously.
      const signature = `${x},${y},${z},${t.x},${t.y},${t.z}`
      if (signature === lastBroadcast) {
        if (!pointerInside) driving = false
        return
      }
      lastBroadcast = signature
      twinStore.getState().syncCamera([x, y, z], [t.x, t.y, t.z])
    }
    let lastOverlay = twinStore.getState().overlay
    let lastFollowing = twinStore.getState().following
    let lastFinding = -1
    let lastSelected = twinStore.getState().selectedActorId
    let lastTask: string | undefined
    let latestWorld = dataset ? view.world() : undefined
    let lastLiveFrame: LivePickFrame | undefined
    let focusedFace = ''

    // Both are folds over the entire log rather than per-frame state, so they are
    // computed once for this dataset and reused for as long as it is loaded.
    let trafficFold: TrafficGrid | undefined
    // Scratch for the interpolated traffic read, so a per-frame blend allocates nothing.
    let trafficScratch: Float32Array | undefined
    //: When the current overlay was switched on, for the rise-from-the-floor animation.
    //: The render gate has to ask about it directly rather than going through
    //: `needsRender`, which is cleared after each draw — a flag set while drawing would be
    //: wiped before the next frame and the animation would stall on its first step
    //: whenever the clock was paused.
    let revealStartMs = 0
    const revealing = () => performance.now() - revealStartMs < REVEAL_MS
    let congestionFold: Float32Array | undefined
    let congestionReference: Float32Array | undefined
    let densityReference: Float32Array | undefined
    let congestionBucket = -1
    let lastOverlayPaintMs = 0
    let lastOverlayTime = Number.NaN

    /**
     * Paint the active overlay for the day up to `t`.
     *
     * All three follow the playhead. Pick density always did, because the engine folds it
     * per frame; traffic and congestion were whole-day totals that ignored the scrubber
     * entirely — three controls that looked alike and two that quietly did not respond to
     * the one thing the whole app is built around.
     */
    const applyOverlay = (mode: OverlayMode, density: Record<string, number>, t: number) => {
      if (!dataset) return
      lastOverlayPaintMs = performance.now()
      lastOverlayTime = t
      if (mode === 'none') {
        // Following someone fades the racking too. You are down in an aisle at that point,
        // and solid pallet rack between the camera and the person you are watching is the
        // whole problem — the same reason the overlays fade it.
        racking.applyHeatmap({}, palette, twinStore.getState().following)
        surface.apply(undefined, undefined, 0, palette, false)
        return
      }

      // The racking still fades under every overlay, not only under density: columns are
      // what carry the measurement now, and full-brightness racking in front of them is
      // the thing you have to see past.
      racking.applyHeatmap(mode === 'density' ? density : {}, palette, true)

      // Every overlay renders onto the traffic grid, so all three are the same surface
      // asked a different question rather than three visualisations to learn.
      trafficFold ??= trafficGrid(dataset)
      const spec = fieldSpec(trafficFold)

      // Density is cumulative workload. Traffic and congestion are rolling operational
      // views: otherwise a busy day eventually colours the entire facility and stops
      // answering where activity or contention is happening now.
      let field: Float32Array
      let reference: Float32Array
      if (mode === 'traffic') {
        trafficScratch ??= new Float32Array(spec.cols * spec.rows)
        field = trafficAt(trafficFold, t, trafficScratch)
        reference = trafficFold.reference
      } else if (mode === 'congestion') {
        // Re-folded on a coarse bucket rather than per frame: the fold walks the whole
        // log, and at 240x the playhead crosses a bucket far less often than it draws.
        const bucket = Math.floor(t / CONGESTION_BUCKET_MS)
        if (bucket !== congestionBucket) {
          congestionBucket = bucket
          congestionFold = splat(
            dataset,
            congestionByFace(dataset, t, t - OPERATING_WINDOW_MS),
            spec,
          )
        }
        field = congestionFold ?? new Float32Array(spec.cols * spec.rows)
        congestionReference ??= splat(
          dataset,
          withFloor(
            congestionReferenceByFace(dataset),
            MEANINGFUL_PEAK.congestion,
          ),
          spec,
        )
        reference = congestionReference
      } else {
        field = splat(dataset, inferredAisleDensity(dataset, density), spec)
        // Folded from the log rather than reusing the frame. The engine's `pickDensity` is
        // the day *so far*, and a frame cannot be its own scale: the busiest face so far
        // would be painted as the busiest face there will ever be, so the surface hit full
        // height within minutes of the first wave and stayed there.
        densityReference ??= splat(
          dataset,
          inferredAisleDensity(
            dataset,
            withFloor(pickDensityByFace(dataset), MEANINGFUL_PEAK.density),
          ),
          spec,
        )
        reference = densityReference
      }
      // Eased so it settles rather than stopping dead, and clamped at 1 so the surface
      // simply tracks the data once the entrance is over.
      const progress = Math.min(1, (performance.now() - revealStartMs) / REVEAL_MS)
      const reveal = 1 - (1 - progress) ** 3

      surface.apply(spec, field, fieldPeak(field), palette, true, reveal, reference)
    }

    /**
     * Put the follow card above the selected actor's head, in screen space.
     *
     * Written straight to the element's transform rather than through React: this runs at
     * frame rate, and the whole app is arranged so that nothing at frame rate touches the
     * render path. The card's contents update on their own slower cadence.
     */
    const placeFollowCard = (actor: WorldState['actors'][string] | undefined) => {
      const el = followAnchor.el
      if (!el) return
      if (!actor?.visible) {
        el.style.opacity = '0'
        return
      }
      const [x, y, z] = actor.renderPos ?? actor.pos
      // Above the head, not at the feet — and above whatever the actor is carrying, so a
      // raised load does not push through the card.
      FOLLOW_LABEL.set(x, y + 3.2, z)
      FOLLOW_LABEL.project(rig.camera)
      const behind = FOLLOW_LABEL.z > 1
      el.style.opacity = behind ? '0' : '1'
      if (behind) return
      const rect = renderer.domElement.getBoundingClientRect()
      const left = ((FOLLOW_LABEL.x + 1) / 2) * rect.width
      const top = ((1 - FOLLOW_LABEL.y) / 2) * rect.height
      // Both offsets belong in the inline transform. A `-translate-x-1/2` class cannot do
      // the centring here — this assignment replaces the element's whole transform, so the
      // class was silently dropped and the card hung by its left edge off the person's
      // head rather than sitting over it.
      el.style.transform =
        `translate(calc(${left.toFixed(1)}px - 50%), calc(${top.toFixed(1)}px - 100%))`
    }

    const layer = studyLayer(scene, labelHost, dataset)
    const confirmedPicks = meta.presentation?.features.physicalMotion.supported === false ? dataset?.pickMarkers : undefined
    const lastBin = confirmedPicks?.length ? document.createElement('div') : undefined
    const binPoint = new THREE.Vector3()
    if (lastBin) {
      lastBin.className = 'absolute -translate-x-1/2 -translate-y-full rounded-md bg-primary px-2 py-1 text-xs font-semibold text-primary-foreground shadow-md'
      lastBin.hidden = true
      labelHost?.appendChild(lastBin)
    }
    let previousStudy: typeof study

    const projectLabels = () => {
      layer.update(studyRef.current, view.t, rig.camera)
      if (lastBin && confirmedPicks) {
        const bin = confirmedPicks[lastEventIndexAtOrBefore(confirmedPicks, view.t)]?.location
        const pos = bin && master.locations[bin]?.pos
        lastBin.hidden = !pos
        if (pos) {
          binPoint.set(...pos).project(rig.camera)
          lastBin.hidden = Math.abs(binPoint.z) > 1
          if (lastBin.textContent !== bin) lastBin.textContent = bin
          lastBin.style.left = (binPoint.x + 1) * 50 + '%'
          lastBin.style.top = (1 - binPoint.y) * 50 + '%'
        }
      }
      const rect = renderer.domElement.getBoundingClientRect()
      for (const { node, position } of labelNodes) {
        const projected = position.clone().project(rig.camera)
        const behind = projected.z > 1
        // Hidden, not transparent: a label behind the camera must not take a click.
        node.style.visibility = behind ? 'hidden' : 'visible'
        node.style.left = `${((projected.x + 1) / 2) * rect.width}px`
        node.style.top = `${((1 - projected.y) / 2) * rect.height}px`
      }
    }

    const applyDoors = (world: WorldState) => {
      for (const doorId in world.doorOccupied) {
        setDoorOccupied(building, palette, doorId, world.doorOccupied[doorId] !== null)
      }
    }

    let alternatePreviewPending = false
    const draw = (sceneChanged = true) => {
      if (sceneChanged || !liveComposition) {
        projectLabels()
        arrival.update(rig.camera)
      }
      if (alternatePreviewPending && onPreview) {
        alternatePreviewPending = false
        const alternate = document.documentElement.classList.contains('dark') ? 'light' : 'dark'
        const current = palette
        try {
          applyPalette(previewPalette(alternate))
          lighting.render(rig.camera)
          onPreview(renderer.domElement, alternate)
        } finally {
          applyPalette(current)
        }
      }
      const composedCalls = liveComposition?.render(rig.camera, sceneChanged)
      if (!liveComposition) lighting.render(rig.camera)
      if (renderMetrics) renderer.domElement.dataset.drawCalls = String(composedCalls ?? renderer.info.render.calls)
      if (!rigPublished) {
        rigPublished = true
        renderer.domElement.dataset.sceneReady = 'true'
        onRig?.(rig)
        if (onPreview) {
          onPreview(renderer.domElement, document.documentElement.classList.contains('dark') ? 'dark' : 'light')
          alternatePreviewPending = !liveComposition
        }
      }
      needsRender = false
    }

    let nextMarkerPaint = 0
    const frame = () => {
      if (disposed) return
      requestAnimationFrame(frame)

      const now = performance.now()
      // Measure sustained playback only. A hidden tab or the initial scene build is not
      // evidence that the machine cannot draw the warehouse.
      if (autoFallback && document.visibilityState === 'visible' && view.playing && now > graceUntil) {
        if (!sampleStart) sampleStart = now
        sampledFrames += 1
        if (now - sampleStart >= 8_000) {
          if (sampledFrames / ((now - sampleStart) / 1_000) < 15) onUnavailable?.('slow')
          sampleStart = now
          sampledFrames = 0
        }
      } else {
        sampleStart = 0
        sampledFrames = 0
        if (document.visibilityState !== 'visible') graceUntil = now + 5_000
      }
      rig.update(now)
      if (livePicks) {
        const next = liveFrameRef.current
        let markersChanged = false
        if (next && (needsRender || livePickFrameNeedsImmediatePaint(next, lastLiveFrame) ||
          (now >= nextMarkerPaint && next !== lastLiveFrame))) {
          lastLiveFrame = next
          nextMarkerPaint = now + LIVE_MARKER_INTERVAL_MS
          markersChanged = livePicks.apply(next, palette)
          if (markersChanged) {
            renderer.domElement.dataset.confirmedPicks = String(livePicks.mesh.count)
          }
          if (focusedFace !== next.selectedFace) {
            focusedFace = next.selectedFace
            delete renderer.domElement.dataset.settledPickFace
            const location = master.locations[focusedFace]
            if (location) rig.focusOn(location.pos[0], location.pos[2], 35)
          }
        }
        const moving = rig.isMoving()
        const canvas = renderer.domElement
        if (moving) delete canvas.dataset.settledPickFace
        const finishedFocus = !moving && focusedFace && canvas.dataset.settledPickFace !== focusedFace
        const sceneChanged = needsRender || moving || Boolean(finishedFocus)
        if (sceneChanged || markersChanged) {
          draw(sceneChanged)
          if (!moving && focusedFace) canvas.dataset.settledPickFace = focusedFace
        }
        return
      }
      if (!dataset || !actors) return
      const activeStudy = studyRef.current
      if (layer.changed(activeStudy)) {
        actors.group.visible = !activeStudy?.hideActors
        needsRender = true
      }
      if (activeStudy?.at !== previousStudy?.at) {
        previousStudy = activeStudy
        if (activeStudy?.firstActivity !== undefined) {
          const marker = activeStudy.at(activeStudy.firstActivity).markers[0]
          const position = marker && dataset.master.locations[marker.id]?.pos
          if (position) rig.focusOn(position[0], position[2], Math.max(12, (marker.height ?? 0) * 2))
        }
      }
      if (lastComparison !== comparisonRef.current) { lastComparison = comparisonRef.current; needsRender = true }

      const state = twinStore.getState()
      const sync = state.cameraSync
      if (sync && sync.nonce !== lastSyncNonce) {
        lastSyncNonce = sync.nonce
        // Never applied to the viewport being driven: that is the one that sent it, and
        // writing it back mid-drag fights the user's own pointer.
        if (!driving) {
          rig.applyCamera(sync.position, sync.target)
          needsRender = true
        }
      }
      if (state.cameraNonce !== lastCameraNonce) {
        lastCameraNonce = state.cameraNonce
        rig.focus(state.cameraPreset)
        needsRender = true
      }
      // The tour moves three things at once: camera, clock and overlay. Driven from the
      // index rather than from a callback so a scrub or a manual camera move during a
      // tour is not fought over — the next step simply reasserts all three.
      if (state.tourIndex !== lastFinding) {
        lastFinding = state.tourIndex
        const finding = state.tour[state.tourIndex]
        if (finding) {
          rig.focusOn(finding.position[0], finding.position[1])
          engine.seek(finding.window[0])
          twinStore.getState().setOverlay(OVERLAY_FOR_FINDING[finding.kind] ?? 'none')
        }
        needsRender = true
      }
      if (state.overlay !== lastOverlay || state.following !== lastFollowing) {
        lastOverlay = state.overlay
        lastFollowing = state.following
        revealStartMs = performance.now()
        applyOverlay(state.overlay, latestWorld?.pickDensity ?? {}, latestWorld?.t ?? 0)
        needsRender = true
      }
      // Following one operator means the route has to move on when they do. The world
      // already carries which order an actor is working, so this is an O(1) check per
      // frame rather than rescanning the log: when the task changes, redraw the route.
      const selectedTask = state.selectedActorId
        ? latestWorld?.actors[state.selectedActorId]?.meta?.orderId
        : undefined
      if (state.selectedActorId !== lastSelected || selectedTask !== lastTask) {
        lastTask = selectedTask
        lastSelected = state.selectedActorId
        // Routes are read straight from the event log, so the line is the same polyline
        // the actor is animated along rather than a curve fitted to it.
        pickPath.show(
          lastSelected ? routeOf(dataset, lastSelected, latestWorld?.t) : null,
          palette,
        )
        needsRender = true

        // Newly selected: close in on them once. After this the follow keeps whatever
        // distance and angle the viewer settles on, so the zoom is an opening move rather
        // than something that fights every attempt to pull back.
        const picked = lastSelected ? latestWorld?.actors[lastSelected] : undefined
        if (picked?.visible && state.following) {
          const [x, , z] = picked.renderPos ?? picked.pos
          rig.focusOn(x, z, FOLLOW_DISTANCE)
        }
      }

      // Riding the selected actor. Done every frame rather than on change, because the
      // point is that they move — and only while they are on the floor: an actor that goes
      // invisible between tasks would otherwise drag the camera to wherever it was last
      // parked.
      if (state.following && state.selectedActorId) {
        const rider = latestWorld?.actors[state.selectedActorId]
        if (rider?.visible) {
          const [x, , z] = rider.renderPos ?? rider.pos
          rig.follow(x, z)
          needsRender = true
        }
      }

      // The task card is pinned above whoever is selected, following them even when the
      // camera is not — detaching the follow should not leave the card stranded across the
      // building from the person it describes.
      placeFollowCard(state.selectedActorId ? latestWorld?.actors[state.selectedActorId] : undefined)

      // While playing, the engine pushes a frame per rAF and we always redraw. Paused, we
      // only redraw when something actually changed — the spec's `frameloop="demand"`.
      // Camera motion counts as a change: a preset tween runs for most of a second and an
      // orbit keeps damping after the pointer is released, and neither touches the world.
      broadcastCamera()

      const redraw = view.playing || needsRender || alternatePreviewPending || pointerInside || rig.isMoving() || revealing()
      if (renderMetrics) renderer.domElement.dataset.frameIdle = String(!redraw)
      if (redraw) {
        const world = latestWorld
        if (world) {
          actors.update(world, palette, state.selectedActorId)
          if (renderMetrics) {
            renderer.domElement.dataset.fleet = JSON.stringify(actors.renderedFleet())
            if (dataset?.handoffs.size) {
              const transfers = dataset.handoffs.get(Math.floor(world.t / 1000)) ?? []
              renderer.domElement.dataset.transfers = JSON.stringify(transfers.flatMap(({operator,carton}) => {
                const worker = world.actors[operator]
                const box = world.actors[carton]
                return worker?.handoffPose && box?.renderPos ? [{operator,carton,at:world.t,worker:worker.renderPos,box:box.renderPos}] : []
              }))
            }
            renderer.domElement.dataset.visiblePickCarts = String(actors.visiblePickCarts())
            renderer.domElement.dataset.visibleTruckRigs = String(actors.visibleTruckRigs())
          }
          if (shuttle) {
            const { stored, running } = shuttle.apply(world)
            renderer.domElement.dataset.storedTotes = String(stored)
            renderer.domElement.dataset.activeShuttleMachines = String(running)
          }
          differences.update(world, comparisonRef.current?.())
          applyDoors(world)
          if (state.selectedActorId) pickPath.setTime(world.t)
          // The measurements change on the replay clock, not at display refresh rate.
          // Keep the entrance animation smooth, then refresh at most ten times a second.
          if (state.overlay !== 'none' && (
            revealing() ||
            (world.t !== lastOverlayTime && (now - lastOverlayPaintMs >= 100 || Math.abs(world.t - lastOverlayTime) > 5000))
          )) applyOverlay(state.overlay, world.pickDensity, world.t)
        }
        draw()
      }
    }

    const unsubscribe = dataset && view.subscribe({
      onFrame: (world) => {
        latestWorld = world
        needsRender = true
      },
    })

    // Draw the loaded state immediately, before the first play.
    requestAnimationFrame(frame)

    // -- palette + resize ---------------------------------------------------------------

    const applyPalette = (next: Palette) => {
      palette = next
      scene.background = new THREE.Color(palette.sky)
      scene.fog = new THREE.Fog(palette.fog, fogNear, fogFar)
      lighting.retint(palette)
      building.retint(palette)
      dressing.retint(palette)
      arrival.retint(palette)
      racking.retint(palette)
      actors?.retint(palette)
      shuttle?.retint(palette)
      pickPath.retint(palette)
      floor.retint(palette)
      needsRender = true
    }
    const stopWatchingPalette = watchPalette(applyPalette)

    const observer = new ResizeObserver(() => {
      const w = host.clientWidth || 1
      const h = host.clientHeight || 1
      renderer.setSize(w, h)
      lighting.resize(w, h)
      liveComposition?.resize()
      rig.resize(w, h)
      needsRender = true
    })
    observer.observe(host)

    return () => {
      disposed = true
      if (rigPublished) onRig?.(null)
      if (cameraMemory) {
        const p = rig.camera.position
        const t = rig.controls.target
        cameraMemory.current = { position: [p.x, p.y, p.z], target: [t.x, t.y, t.z] }
      }
      if (unsubscribe) unsubscribe()
      stopWatchingPalette()
      observer.disconnect()
      renderer.domElement.removeEventListener('pointermove', onPointerMove)
      renderer.domElement.removeEventListener('pointerdown', startDriving)
      renderer.domElement.removeEventListener('wheel', startDriving)
      renderer.domElement.removeEventListener('pointerleave', onPointerLeave)
      renderer.domElement.removeEventListener('click', onClick)
      renderer.domElement.removeEventListener('pointerdown', preventCanvasSelection)
      renderer.domElement.removeEventListener('webglcontextlost', onContextLost)
      layer.dispose()
      lastBin?.remove()
      for (const { node } of labelNodes) node.remove()
      rig.dispose()
      actors?.dispose()
      liveComposition?.dispose()
      livePicks?.dispose()
      shuttle?.dispose()
      pickPath.dispose()
      surface.dispose()
      floor.dispose()
      building.dispose()
      dressing.dispose()
      arrival.dispose()
      differences.dispose()
      lighting.dispose()
      renderer.dispose()
      host.removeChild(renderer.domElement)
    }
    // `onRig` and `onZone` are deliberately not dependencies: a new callback identity must not rebuild the scene.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [dataset, models, facility, fixtures, view, fidelity])

  return (
    <div className="relative h-full w-full">
      <div ref={hostRef} className="h-full w-full" />
      <div ref={labelsRef} className="pointer-events-none absolute inset-0 overflow-hidden" />
    </div>
  )
}
