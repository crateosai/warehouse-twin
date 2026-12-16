/**
 * The store — wires the engine's clock and selection into React.
 *
 * Holds only what the overlay renders. The 3D scene never reads from here: it subscribes
 * to the engine directly and reads world state per frame, so dragging the camera or
 * playing at 240x does not push React through a render.
 */

import { createStore } from 'zustand/vanilla'
import { useStore } from 'zustand'

import type { CameraPreset } from './config/facility'
import type { EngineStatus, UiSnapshot } from './engine'
import { TwinEngine } from './engine'
import type { LoadedDataset } from './runtime/load'
import type { OverlayMode } from './runtime/overlays'
import type { Finding } from './runtime/findings'

export type CameraPresetId = CameraPreset['id']

export interface TwinState {
  status: EngineStatus
  error?: string
  dataset?: LoadedDataset

  /** Throttled mirror of the engine's clock + KPI state. */
  ui?: UiSnapshot

  /** Pinned entity shown in the inspector. */
  selectedActorId: string | null
  /** Actor under the cursor, driving the tooltip. */
  hoveredActorId: string | null

  cameraPreset: CameraPresetId
  /** Bumped whenever a preset is requested, so re-selecting the same one still tweens. */
  cameraNonce: number

  /**
   * Which analysis layer is on. A mode rather than a set of booleans: the overlays answer
   * different questions about the same floor and are read one at a time, and two of them
   * colour the same racking mesh, so they cannot both be on anyway.
   */
  overlay: OverlayMode
  /**
   * Whether the camera is riding the selected actor.
   *
   * Separate from selection rather than implied by it: you often want to keep someone
   * pinned in the inspector while looking somewhere else, and a follow you cannot detach
   * from without losing the record is a worse tool than one you can.
   */
  following: boolean
  /**
   * The issue tour: checks grouped by measure, walked one at a time.
   *
   * State lives here rather than in the tour component because three things have to move
   * together — the camera, the clock and the overlay — and they are owned by three
   * different parts of the app. A shared index is the only thing all three can watch.
   */
  tour: Finding[]
  tourIndex: number
  tourRunning: boolean
  /**
   * Camera state broadcast from whichever viewport the pointer is over.
   *
   * Presets were already shared — every rig watches `cameraNonce` — but orbiting one
   * canvas left the other where it was, so a comparison could end up showing the same
   * building from two angles. Two sides at different angles compare nothing, which is the
   * same argument that makes the overlay mode shared.
   *
   * This is a core capability of `SceneView` rather than anything comparison-specific: any
   * layer that puts more than one viewport on screen needs them pointed the same way. With
   * a single viewport — the core app — it is inert, because the only rig that broadcasts is
   * the one the pointer is in and that rig never applies what it sent.
   *
   * Broadcast rather than slaved to a designated pane, so either side can be driven and
   * the other follows. The `nonce` is what stops a rig re-applying its own broadcast and
   * fighting its own controls.
   */
  cameraSync?: { position: [number, number, number]; target: [number, number, number]; nonce: number }
  showPaths: boolean

  setStatus: (status: EngineStatus, error?: string) => void
  setDataset: (dataset: LoadedDataset) => void
  setUi: (ui: UiSnapshot) => void
  select: (actorId: string | null) => void
  setFollowing: (following: boolean) => void
  hover: (actorId: string | null) => void
  focusCamera: (preset: CameraPresetId) => void
  setOverlay: (overlay: OverlayMode) => void
  startTour: (findings: Finding[]) => void
  stopTour: () => void
  goToFinding: (index: number) => void
  syncCamera: (position: [number, number, number], target: [number, number, number]) => void
  togglePaths: () => void
}

export const twinStore = createStore<TwinState>((set) => ({
  status: 'idle',
  selectedActorId: null,
  hoveredActorId: null,
  cameraPreset: 'overview',
  cameraNonce: 0,
  overlay: 'none',
  following: false,
  tour: [],
  tourIndex: -1,
  tourRunning: false,
  cameraSync: undefined,
  showPaths: false,

  setStatus: (status, error) => set({ status, error }),
  setDataset: (dataset) => set({ dataset }),
  setUi: (ui) => set({ ui }),
  // Selecting an actor starts following it — that is what clicking someone means — and
  // deselecting necessarily stops.
  select: (actorId) => set({ selectedActorId: actorId, following: actorId !== null }),
  setFollowing: (following) => set({ following }),
  hover: (actorId) => set({ hoveredActorId: actorId }),
  focusCamera: (preset) =>
    set((state) => ({ cameraPreset: preset, cameraNonce: state.cameraNonce + 1 })),
  setOverlay: (overlay) => set({ overlay }),
  startTour: (findings) => set({ tour: findings, tourIndex: 0, tourRunning: true }),
  stopTour: () => set({ tourRunning: false, tourIndex: -1 }),
  syncCamera: (position, target) =>
    set((state) => ({
      cameraSync: { position, target, nonce: (state.cameraSync?.nonce ?? 0) + 1 },
    })),
  goToFinding: (index) =>
    set((state) => {
      if (!state.tour.length) return state
      // Wraps, so an unattended tour loops rather than ending on a blank screen.
      const next = (index + state.tour.length) % state.tour.length
      return { tourIndex: next }
    }),
  togglePaths: () => set((state) => ({ showPaths: !state.showPaths })),
}))

/** The single engine instance for the app's lifetime. */
export const engine = new TwinEngine()

/** Connect engine notifications to the store. Called once, from App. */
export function connectEngine(): () => void {
  const { setStatus, setUi } = twinStore.getState()
  return engine.subscribe({
    onStatus: (status, error) => setStatus(status, error),
    onUi: (snapshot) => setUi(snapshot),
  })
}

export function useTwinStore<T>(selector: (state: TwinState) => T): T {
  return useStore(twinStore, selector)
}

/** Read the store outside React (event handlers, agent actions). */
export function twinState(): TwinState {
  return twinStore.getState()
}
